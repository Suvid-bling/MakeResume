"""Generate "create" tailor mode content: new resume text written from a job
description, styled after a user-chosen sample, merged onto an unmodified
master resume skeleton.

Unlike the other tailor modes, this one does not go through
``app.services.improver.apply_diffs`` or ``refine_resume`` — those enforce
truthfulness against the master, which "create" explicitly does not follow
for its generated fields (title, summary, work titles/bullets, skills, and the
rows of any project a requested work / projects balance resizes).
Everything else (company, location, years, entry count, education, projects,
languages, certifications, awards, customSections, sectionMeta) is copied
from the master by :func:`merge_created_content`, never touched by the LLM.
"""

from __future__ import annotations

import copy
import difflib
import json
import logging
import re
from collections import Counter
from typing import Any

from app.llm import complete_json
from app.prompts import (
    CREATE_PROJECTS_ADDENDUM,
    CREATE_RESUME_PROMPT,
    CREATE_RESUME_REPAIR_PROMPT,
    HEAVY_RESUME_PROMPT,
    HEAVY_RESUME_REPAIR_PROMPT,
    get_language_name,
)
from app.schemas.models import CreateCheckItem, ResumeData
from app.services.business_layout import PARAGRAPH_STYLE, layout_rows
from app.services.content_budget import (
    ContentBudget,
    business_layout_rules,
    plan_budget,
    render_budget_block,
)
from app.services.improver import (
    _prepare_keywords_for_prompt,
    _resolve_path,
    _sanitize_user_input,
    _set_at_path,
)
from app.services.page_fit import (
    LayoutMeasurement,
    fill_window_text,
    format_pages,
)
from app.services.style_profile import (
    _SKILL_LABEL_RE,
    StyleProfile,
    _bullet_length,
    bullet_targets,
)
from app.services.writing_quality import scrub_em_dashes

logger = logging.getLogger(__name__)

# A generated row starting with an arrow is a result row; any leading row
# marker (the arrow, "-", "*", "•", "1.") is stripped from the stored text.
_RESULT_ROW_RE = re.compile(r"^\s*(?:->|→|➜)")
_ROW_MARKER_RE = re.compile(r"^\s*(?:->|→|➜|[-*•]+|\d+[.)])\s*")


def _check_codes(checks: list[CreateCheckItem]) -> dict[str, int]:
    """Check codes with counts, for logs. Never includes ``detail`` (may hold resume text)."""
    return dict(Counter(c.code for c in checks))


# Overlap thresholds for "did the LLM copy the sample" detection.
_ZH_OVERLAP_CHARS = 12
_EN_OVERLAP_WORDS = 8
_EN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*")
_BULLET_PATH_RE = re.compile(r"\.description\[\d+\]$")


# ---------------------------------------------------------------------------
# Work skeleton: what the LLM is told about the master's work entries
# ---------------------------------------------------------------------------


def build_work_skeleton(master_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Index/company/location/years for every master work entry, in order."""
    entries = master_data.get("workExperience") or []
    skeleton: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        skeleton.append(
            {
                "index": index,
                "company": str(entry.get("company") or "").strip(),
                "location": str(entry.get("location") or "").strip(),
                "years": str(entry.get("years") or "").strip(),
            }
        )
    return skeleton


def render_work_skeleton(skeleton: list[dict[str, Any]], targets: list[int]) -> str:
    """Readable "index | company | location | years | target bullets" lines."""
    if not skeleton:
        return "(no work experience entries — write only title, summary and skills)"
    lines = []
    for entry, target in zip(skeleton, targets):
        parts = [
            str(entry["index"]),
            entry["company"] or "(unnamed company)",
            entry["location"] or "",
            entry["years"] or "",
            f"target bullets: {target}",
        ]
        lines.append(" | ".join(p for p in parts if p))
    return "\n".join(lines)


def _prompt_rows(entry: dict[str, Any]) -> list[str]:
    """An entry's rows as the prompts show them (result rows get a "-> " prefix)."""
    styles = entry.get("descriptionStyles")
    rows: list[str] = []
    for row_index, row in enumerate(entry.get("description") or []):
        if not isinstance(row, str) or not row.strip():
            continue
        is_result = (
            isinstance(styles, list)
            and row_index < len(styles)
            and styles[row_index] == "result"
        )
        rows.append(f"-> {row}" if is_result else row)
    return rows


def build_project_skeleton(master_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Index/name/role/years of every master project that has rows to rewrite."""
    skeleton: list[dict[str, Any]] = []
    for index, entry in enumerate(master_data.get("personalProjects") or []):
        if not isinstance(entry, dict) or not _prompt_rows(entry):
            continue
        skeleton.append(
            {
                "index": index,
                "name": str(entry.get("name") or "").strip(),
                "role": str(entry.get("role") or "").strip(),
                "years": str(entry.get("years") or "").strip(),
            }
        )
    return skeleton


def project_row_targets(
    master_data: dict[str, Any],
    skeleton: list[dict[str, Any]],
    cap: int | None,
    budget: ContentBudget | None = None,
) -> list[int]:
    """A project keeps its row count unless the budget balances work and projects
    (a user's per-entry cap still applies)."""
    entries = master_data.get("personalProjects") or []
    targets: list[int] = []
    for project in skeleton:
        count = len(_prompt_rows(entries[project["index"]]))
        planned = (
            budget.entry(f"personalProjects[{project['index']}].description")
            if budget is not None
            else None
        )
        if planned is not None:
            count = planned.target_rows
        targets.append(max(1, min(count, cap) if cap is not None else count))
    return targets


def rewritten_project_skeleton(
    master_data: dict[str, Any], budget: ContentBudget | None, *, heavy: bool
) -> list[dict[str, Any]]:
    """The projects whose rows the LLM writes: all of them in heavy mode, otherwise
    only those a work / projects balance resizes."""
    skeleton = build_project_skeleton(master_data)
    if heavy:
        return skeleton
    planned = budget.planned_project_indexes() if budget is not None else set()
    return [project for project in skeleton if project["index"] in planned]


def _projects_addendum(
    data: dict[str, Any], skeleton: list[dict[str, Any]], targets: list[int]
) -> str:
    return CREATE_PROJECTS_ADDENDUM.format(
        project_skeleton=render_project_skeleton(data, skeleton, targets)
    )


def render_heavy_work_skeleton(
    master_data: dict[str, Any], skeleton: list[dict[str, Any]], targets: list[int]
) -> str:
    """Each work entry's identity and its original rows, for the Heavy prompts."""
    if not skeleton:
        return "(no work experience entries: write only title, summary and skills)"
    entries = master_data.get("workExperience") or []
    blocks: list[str] = []
    for entry, target in zip(skeleton, targets):
        source = entries[entry["index"]]
        head = " | ".join(
            part
            for part in (
                str(entry["index"]),
                entry["company"] or "(unnamed company)",
                str(source.get("title") or "").strip(),
                entry["location"],
                entry["years"],
                f"target rows: {target}",
            )
            if part
        )
        rows = _prompt_rows(source)
        body = (
            [f"  - {row}" for row in rows]
            if rows
            else ["  (no rows yet: write new ones for this role)"]
        )
        blocks.append("\n".join([head, *body]))
    return "\n".join(blocks)


def render_project_skeleton(
    master_data: dict[str, Any], skeleton: list[dict[str, Any]], targets: list[int]
) -> str:
    """Each project's identity and its original rows, for the Heavy prompts."""
    if not skeleton:
        return "(no personal projects)"
    entries = master_data.get("personalProjects") or []
    blocks: list[str] = []
    for project, target in zip(skeleton, targets):
        head = " | ".join(
            part
            for part in (
                str(project["index"]),
                project["name"] or "(unnamed project)",
                project["role"],
                project["years"],
                f"target rows: {target}",
            )
            if part
        )
        rows = _prompt_rows(entries[project["index"]])
        blocks.append("\n".join([head, *[f"  - {row}" for row in rows]]))
    return "\n".join(blocks)


def render_master_skills(master_data: dict[str, Any]) -> str:
    skills = (master_data.get("additional") or {}).get("technicalSkills") or []
    listed = [s.strip() for s in skills if isinstance(s, str) and s.strip()]
    return "\n".join(f"- {s}" for s in listed) if listed else "(none)"


# ---------------------------------------------------------------------------
# Style rules rendered into the prompt
# ---------------------------------------------------------------------------


def render_style_rules(
    profile: StyleProfile,
    targets: list[int],
    *,
    same_language: bool,
    budgeted: bool = False,
    business_layout: bool = False,
    heavy: bool = False,
) -> str:
    """Render ``profile`` into a numbered rule list for the generation prompt.

    With ``heavy`` the skills are always asked for as labeled rows, even when the
    sample's skills are flat (the Heavy prompt caps them at three rows).

    With ``budgeted`` the content budget decides row counts and line limits, so the
    sample only drives tone, structure and the typical row length.

    With ``business_layout`` work entries are business paragraphs whose result is
    optional: no "nearly every bullet needs a number" rule, no per-bullet length range
    (the budget's paragraph limit applies) and a sentence structure that makes the
    result conditional.
    """
    rules: list[str] = []
    if targets and not budgeted:
        rules.append("- Match the target bullet count given for each entry below (±1).")
    if profile.quantified_ratio >= 0.5 and not business_layout:
        rules.append(
            "- Nearly every bullet should state a quantified result (a number, "
            "percentage, count or duration), as in the reference sample."
        )
    if profile.skills_grouped or heavy:
        label_style = (
            "Label: a, b" if profile.skills_separator == ", " else "Label：a、b"
        )
        rules.append(
            f'- Group the skills into labeled rows like "{label_style}", one row '
            "per category, as the reference sample does."
        )
    rules.append(
        f"- Write the summary as {profile.summary_sentences} sentence"
        f"{'s' if profile.summary_sentences != 1 else ''}, like the reference sample."
    )
    if same_language and business_layout:
        rules.append(
            "- Match the reference sample's sentence structure: say what was done "
            "(object, with tools/technologies named), and only when that work can be "
            "measured, end with its result."
        )
    elif same_language:
        unit = "characters" if profile.language == "zh" else "words"
        limit = " (never above the content budget's line limit)" if budgeted else ""
        rules.append(
            f"- Keep each bullet roughly {profile.bullet_length_min} to "
            f"{profile.bullet_length_max} {unit} long, like the reference sample{limit}."
        )
        rules.append(
            "- Match the reference sample's sentence structure: action, object "
            "(with tools/technologies named), then result."
        )
    return "\n".join(rules)


def render_writing_style_rule(profile: StyleProfile, *, same_language: bool) -> str:
    """A single extra rule for the writing-loop rewrite prompt's mode_rule slot."""
    if not same_language:
        return ""
    unit = "characters" if profile.language == "zh" else "words"
    return (
        "6. Style: keep each rewritten line about "
        f"{profile.bullet_length_min} to {profile.bullet_length_max} {unit} "
        "long, matching the reference style sample this resume was generated "
        "from, as long as rules 2 and 3 hold.\n"
    )


def revert_style_drift(
    before: dict[str, Any],
    after: dict[str, Any],
    rewritten_paths: list[str],
    profile: StyleProfile,
) -> dict[str, Any]:
    """Undo a writing-loop rewrite that pushed a bullet out of the style's length range.

    Only considers bullet paths (``...description[i]``) that the writing loop
    actually rewrote. A bullet that was already outside the range before the
    rewrite is left as the loop produced it — there was nothing to preserve.
    """
    result = copy.deepcopy(after)
    low, high = profile.bullet_length_min, profile.bullet_length_max
    for path in rewritten_paths:
        if not _BULLET_PATH_RE.search(path):
            continue
        before_val, before_ok = _resolve_path(before, path)
        after_val, after_ok = _resolve_path(result, path)
        if not (before_ok and after_ok):
            continue
        if not (isinstance(before_val, str) and isinstance(after_val, str)):
            continue
        before_in_range = low <= _bullet_length(before_val, profile.language) <= high
        after_in_range = low <= _bullet_length(after_val, profile.language) <= high
        if before_in_range and not after_in_range:
            _set_at_path(result, path, before_val)
    return result


# ---------------------------------------------------------------------------
# Shape validation (response_validator for complete_json)
# ---------------------------------------------------------------------------


def _validate_created_shape(
    result: dict[str, Any],
    expected_indices: set[int],
    *,
    heavy: bool = False,
    expected_project_indices: set[int] | None = None,
) -> dict[str, Any]:
    """Validate the LLM's create-mode output shape. Raises ValueError on failure.

    With ``heavy`` the work entries keep their own titles (none is expected) and the
    personal projects named in ``expected_project_indices`` must each come back with
    rows.
    """
    title = result.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("create response requires a non-empty 'title'")
    summary = result.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("create response requires a non-empty 'summary'")

    work = result.get("workExperience")
    if not isinstance(work, list):
        raise ValueError("create response requires a 'workExperience' list")
    seen_indices: set[int] = set()
    for item in work:
        if not isinstance(item, dict):
            raise ValueError("each workExperience item must be an object")
        index = item.get("index")
        if not isinstance(index, int) or index not in expected_indices:
            raise ValueError(f"workExperience item has an unexpected index: {index!r}")
        if index in seen_indices:
            raise ValueError(f"workExperience index {index} repeated")
        seen_indices.add(index)
        if not heavy:
            item_title = item.get("title")
            if not isinstance(item_title, str) or not item_title.strip():
                raise ValueError(f"workExperience[{index}] requires a non-empty title")
        description = item.get("description")
        if (
            not isinstance(description, list)
            or not description
            or not all(isinstance(d, str) and d.strip() for d in description)
        ):
            raise ValueError(
                f"workExperience[{index}] requires at least one non-empty bullet"
            )
    if seen_indices != expected_indices:
        raise ValueError(
            f"workExperience must cover indices {sorted(expected_indices)}, "
            f"got {sorted(seen_indices)}"
        )

    if heavy or expected_project_indices:
        _validate_project_rows(result, expected_project_indices or set())

    skills = result.get("technicalSkills")
    if (
        not isinstance(skills, list)
        or not skills
        or not all(isinstance(s, str) and s.strip() for s in skills)
    ):
        raise ValueError("create response requires a non-empty 'technicalSkills' list")

    return result


def _validate_project_rows(result: dict[str, Any], expected: set[int]) -> None:
    projects = result.get("personalProjects")
    if projects is None and not expected:
        return
    if not isinstance(projects, list):
        raise ValueError("response requires a 'personalProjects' list")
    seen: set[int] = set()
    for item in projects:
        if not isinstance(item, dict):
            raise ValueError("each personalProjects item must be an object")
        index = item.get("index")
        if not isinstance(index, int) or index not in expected:
            raise ValueError(
                f"personalProjects item has an unexpected index: {index!r}"
            )
        if index in seen:
            raise ValueError(f"personalProjects index {index} repeated")
        seen.add(index)
        description = item.get("description")
        if (
            not isinstance(description, list)
            or not description
            or not all(isinstance(d, str) and d.strip() for d in description)
        ):
            raise ValueError(
                f"personalProjects[{index}] requires at least one non-empty row"
            )
    if seen != expected:
        raise ValueError(
            f"personalProjects must cover indices {sorted(expected)}, got {sorted(seen)}"
        )


# ---------------------------------------------------------------------------
# Merge: everything the master owns, plus the LLM's generated fields
# ---------------------------------------------------------------------------


def _parse_generated_rows(
    raw_rows: Any, raw_styles: Any
) -> tuple[list[str], list[str]]:
    """Stored rows and their styles from the LLM's rows.

    A row written as "-> outcome" (also the arrow characters) is a result row.
    """
    bullets: list[str] = []
    styles: list[str] = []
    for row_index, raw_row in enumerate(raw_rows or []):
        raw = str(raw_row).strip()
        is_result = bool(_RESULT_ROW_RE.match(raw)) or (
            isinstance(raw_styles, list)
            and row_index < len(raw_styles)
            and raw_styles[row_index] == "result"
        )
        text = scrub_em_dashes(_ROW_MARKER_RE.sub("", raw).strip())
        if text:
            bullets.append(text)
            styles.append("result" if is_result else "bullet")
    return bullets, styles


# Heavy rewrite keeps the Skills section to this many labeled rows.
HEAVY_MAX_SKILL_ROWS = 3


def _count_skill_rows(skills: list[Any]) -> int:
    return sum(
        1 for s in skills if isinstance(s, str) and _SKILL_LABEL_RE.match(s.strip())
    )


def _cap_skill_rows(skills: list[Any], limit: int) -> list[Any]:
    """Keep the first ``limit`` labeled rows ("Label: a, b") of a grouped list.

    A flat list (no labeled rows) is left as it is: the style check asks for a repair.
    """
    if _count_skill_rows(skills) <= limit:
        return skills
    kept: list[Any] = []
    rows = 0
    for item in skills:
        if isinstance(item, str) and _SKILL_LABEL_RE.match(item.strip()):
            rows += 1
            if rows > limit:
                break
        kept.append(item)
    return kept


def merge_created_content(
    master_data: dict[str, Any],
    content: dict[str, Any],
    *,
    role_title: str,
    max_bullets_per_entry: int | None,
    business_layout: bool = False,
    heavy: bool = False,
    project_indices: set[int] | None = None,
) -> dict[str, Any]:
    """Merge generated ``content`` onto an unmodified copy of ``master_data``.

    Only personalInfo.title, summary, each work entry's title/description and
    additional.technicalSkills change. Everything else — company, location,
    years, entry count, education, projects, languages, certifications,
    awards, customSections, sectionMeta — is the master's, untouched.

    With ``business_layout`` each work entry's rows are laid out as business paragraphs
    first (``business_layout.layout_rows``: ` -> ` markers become the separator, stray
    result and source rows fold or go) and every row is ``plain``.

    With ``heavy`` each work entry keeps its own title, the rows of the personal
    projects are replaced too (their names, roles and years stay), and a grouped
    skills list keeps at most ``HEAVY_MAX_SKILL_ROWS`` labeled rows. Without
    ``heavy``, only the projects in ``project_indices`` have their rows replaced.
    """
    result = copy.deepcopy(master_data)

    personal_info = dict(result.get("personalInfo") or {})
    chosen_title = (role_title or content.get("title") or "").strip()
    if chosen_title:
        personal_info["title"] = chosen_title
    result["personalInfo"] = personal_info

    result["summary"] = scrub_em_dashes(str(content.get("summary", "")).strip())

    by_index = {
        item["index"]: item
        for item in content.get("workExperience", [])
        if isinstance(item, dict) and isinstance(item.get("index"), int)
    }
    work_entries = result.get("workExperience") or []
    for index, entry in enumerate(work_entries):
        if not isinstance(entry, dict):
            continue
        generated = by_index.get(index)
        if generated is None:
            continue
        if not heavy:
            entry["title"] = scrub_em_dashes(str(generated.get("title", "")).strip())
        if business_layout:
            bullets = layout_rows(generated.get("description", []))
            styles = [PARAGRAPH_STYLE] * len(bullets)
        else:
            bullets, styles = _parse_generated_rows(
                generated.get("description", []), generated.get("descriptionStyles")
            )
        if max_bullets_per_entry is not None:
            bullets = bullets[:max_bullets_per_entry]
            styles = styles[:max_bullets_per_entry]
        entry["description"] = bullets
        entry["descriptionStyles"] = styles

    if heavy or project_indices:
        by_project = {
            item["index"]: item
            for item in content.get("personalProjects") or []
            if isinstance(item, dict) and isinstance(item.get("index"), int)
        }
        for index, project in enumerate(result.get("personalProjects") or []):
            generated = by_project.get(index)
            if generated is None or not isinstance(project, dict):
                continue
            if not heavy and index not in (project_indices or set()):
                continue
            rows, row_styles = _parse_generated_rows(
                generated.get("description", []), generated.get("descriptionStyles")
            )
            if max_bullets_per_entry is not None:
                rows = rows[:max_bullets_per_entry]
                row_styles = row_styles[:max_bullets_per_entry]
            if rows:
                project["description"] = rows
                project["descriptionStyles"] = row_styles

    seen_skills: set[str] = set()
    skills: list[str] = []
    generated_skills = list(content.get("technicalSkills", []))
    if heavy:
        generated_skills = _cap_skill_rows(generated_skills, HEAVY_MAX_SKILL_ROWS)
    for raw in generated_skills:
        skill = scrub_em_dashes(str(raw).strip())
        key = skill.casefold()
        if skill and key not in seen_skills:
            seen_skills.add(key)
            skills.append(skill)
    additional = dict(result.get("additional") or {})
    additional["technicalSkills"] = skills
    result["additional"] = additional

    return ResumeData.model_validate(result).model_dump()


# ---------------------------------------------------------------------------
# Style/grounding checks and the single repair pass
# ---------------------------------------------------------------------------


def _generated_text_corpus(content: dict[str, Any]) -> str:
    parts = [str(content.get("title", "")), str(content.get("summary", ""))]
    for item in content.get("workExperience", []):
        if isinstance(item, dict):
            parts.append(str(item.get("title", "")))
            parts.extend(str(b) for b in item.get("description", []))
    for item in content.get("personalProjects") or []:
        if isinstance(item, dict):
            parts.extend(str(b) for b in item.get("description", []))
    parts.extend(str(s) for s in content.get("technicalSkills", []))
    return "\n".join(parts)


def _already_grounded(term: str, grounding_text: str) -> bool:
    return term.strip().casefold() in grounding_text.casefold()


def _overlap_issue(
    sample_bullet: str, generated_text: str, language: str, grounding_text: str
) -> str | None:
    """A verbatim chunk of ``sample_bullet`` found in ``generated_text``, else None."""
    lowered_generated = generated_text.casefold()
    if language == "zh":
        chars = [c for c in sample_bullet if not c.isspace()]
        if len(chars) < _ZH_OVERLAP_CHARS:
            return None
        for start in range(len(chars) - _ZH_OVERLAP_CHARS + 1):
            chunk = "".join(chars[start : start + _ZH_OVERLAP_CHARS])
            if chunk and chunk.casefold() in lowered_generated:
                if not _already_grounded(chunk, grounding_text):
                    return chunk
        return None
    words = _EN_WORD_RE.findall(sample_bullet)
    if len(words) < _EN_OVERLAP_WORDS:
        return None
    for start in range(len(words) - _EN_OVERLAP_WORDS + 1):
        phrase = " ".join(words[start : start + _EN_OVERLAP_WORDS])
        if phrase.casefold() in lowered_generated:
            if not _already_grounded(phrase, grounding_text):
                return phrase
    return None


def check_created_style(
    content: dict[str, Any],
    profile: StyleProfile,
    targets: list[int],
    *,
    jd_text: str,
    master_text: str,
    same_language: bool,
    from_budget: bool = False,
    business_layout: bool = False,
    heavy: bool = False,
    project_targets: dict[int, int] | None = None,
) -> tuple[list[CreateCheckItem], list[CreateCheckItem]]:
    """Hard (repair-worthy) and soft (informational) style/grounding checks.

    ``targets`` are the row counts each entry should have: the content budget's when
    ``from_budget`` (action rows and result rows counted together), else the style
    sample's. Either way a count more than one away is a ``bullet_count_mismatch``.

    With ``business_layout`` the rows are counted as paragraphs (a stray result row
    folds into the paragraph above, so it must not cost a repair call), and the
    quantification and length-drift notes are skipped: a result is optional there.

    With ``heavy`` the skills must be labeled rows (a flat list is a problem even
    when the style sample is flat) and more than ``HEAVY_MAX_SKILL_ROWS`` rows is a
    problem too.
    """
    hard: list[CreateCheckItem] = []
    soft: list[CreateCheckItem] = []
    grounding_text = f"{jd_text}\n{master_text}"
    generated_text = _generated_text_corpus(content)

    by_index = {
        item["index"]: item
        for item in content.get("workExperience", [])
        if isinstance(item, dict) and isinstance(item.get("index"), int)
    }
    all_bullets: list[str] = []
    for index, target in enumerate(targets):
        entry = by_index.get(index)
        bullets = entry.get("description", []) if entry else []
        bullets = [b for b in bullets if isinstance(b, str)]
        if business_layout:
            bullets = layout_rows(bullets)
        all_bullets.extend(bullets)
        if abs(len(bullets) - target) > 1:
            hard.append(
                CreateCheckItem(
                    code="bullet_count_mismatch",
                    severity="error",
                    path=f"workExperience[{index}].description",
                    detail=(
                        f"Entry {index} has {len(bullets)} rows; "
                        + (
                            "the content budget asks for"
                            if from_budget
                            else "the style sample suggests"
                        )
                        + f" {target}."
                    ),
                )
            )

    projects = {
        item["index"]: item
        for item in content.get("personalProjects") or []
        if isinstance(item, dict) and isinstance(item.get("index"), int)
    }
    for index, target in (project_targets or {}).items():
        rows = (projects.get(index) or {}).get("description") or []
        if abs(len(rows) - target) > 1:
            hard.append(
                CreateCheckItem(
                    code="bullet_count_mismatch",
                    severity="error",
                    path=f"personalProjects[{index}].description",
                    detail=(
                        f"Project {index} has {len(rows)} rows; the content budget "
                        f"asks for {target}."
                    ),
                )
            )

    skills = [s for s in content.get("technicalSkills", []) if isinstance(s, str)]
    if heavy and _count_skill_rows(skills) > HEAVY_MAX_SKILL_ROWS:
        hard.append(
            CreateCheckItem(
                code="skills_too_many_rows",
                severity="error",
                path="technicalSkills",
                detail=(
                    f"The skills list has {_count_skill_rows(skills)} labeled rows; "
                    f"write at most {HEAVY_MAX_SKILL_ROWS}, one short row per category."
                ),
            )
        )
    if (
        (profile.skills_grouped or heavy)
        and len(skills) > 3
        and not any(_SKILL_LABEL_RE.match(s) for s in skills)
    ):
        hard.append(
            CreateCheckItem(
                code="skills_not_grouped",
                severity="error",
                path="technicalSkills",
                detail=(
                    "The style sample groups skills into labeled rows "
                    '("Label: a, b"); the generated skills list is flat.'
                ),
            )
        )

    for term in profile.protected_terms:
        if term.casefold() in generated_text.casefold() and not _already_grounded(
            term, grounding_text
        ):
            hard.append(
                CreateCheckItem(
                    code="sample_overlap",
                    severity="error",
                    path=None,
                    detail=f'Reused a name from the style sample: "{term}"',
                )
            )

    for number in profile.distinctive_numbers:
        if number in generated_text and not _already_grounded(number, grounding_text):
            hard.append(
                CreateCheckItem(
                    code="sample_overlap",
                    severity="error",
                    path=None,
                    detail=f'Reused a number from the style sample: "{number}"',
                )
            )

    for sample_bullet in profile.sample_bullets:
        overlap = _overlap_issue(
            sample_bullet, generated_text, profile.language, grounding_text
        )
        if overlap:
            hard.append(
                CreateCheckItem(
                    code="sample_overlap",
                    severity="error",
                    path=None,
                    detail=f'Copied text from the style sample: "{overlap}"',
                )
            )

    if all_bullets and not business_layout:
        quantified = sum(1 for b in all_bullets if re.search(r"\d", b))
        generated_ratio = quantified / len(all_bullets)
        if profile.quantified_ratio - generated_ratio > 0.25:
            soft.append(
                CreateCheckItem(
                    code="low_quantification",
                    severity="warning",
                    path=None,
                    detail=(
                        f"Only {generated_ratio:.0%} of bullets include a number; "
                        f"the style sample has {profile.quantified_ratio:.0%}."
                    ),
                )
            )
        if same_language:
            low = profile.bullet_length_min * 0.75
            high = profile.bullet_length_max * 1.25
            for index, entry in by_index.items():
                for b_index, bullet in enumerate(entry.get("description", [])):
                    if not isinstance(bullet, str):
                        continue
                    length = _bullet_length(bullet, profile.language)
                    if length < low or length > high:
                        soft.append(
                            CreateCheckItem(
                                code="length_drift",
                                severity="warning",
                                path=f"workExperience[{index}].description[{b_index}]",
                                detail=(
                                    f"Bullet is {length} units long; the style "
                                    f"sample's bullets are {profile.bullet_length_min} "
                                    f"to {profile.bullet_length_max}."
                                ),
                            )
                        )

    summary_sentences = len(
        [
            p
            for p in re.split(r"[。！？.!?]+", str(content.get("summary", "")))
            if p.strip()
        ]
    )
    if abs(summary_sentences - profile.summary_sentences) > 1:
        soft.append(
            CreateCheckItem(
                code="summary_length_drift",
                severity="warning",
                path="summary",
                detail=(
                    f"Summary has {summary_sentences} sentences; the style "
                    f"sample has {profile.summary_sentences}."
                ),
            )
        )

    return hard, soft


# A Heavy row this similar to one of its entry's original rows is a light edit,
# not a rewrite. difflib ratio over the row text (characters, case-folded).
HEAVY_COPY_RATIO = 0.6


def _row_similarity(a: str, b: str) -> float:
    left = _ROW_MARKER_RE.sub("", a).strip().casefold()
    right = _ROW_MARKER_RE.sub("", b).strip().casefold()
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right, autojunk=False).ratio()


def heavy_copy_issues(
    content: dict[str, Any], master_data: dict[str, Any]
) -> list[CreateCheckItem]:
    """Heavy rows that only paraphrase an original row of the same entry."""
    issues: list[CreateCheckItem] = []
    for section in ("workExperience", "personalProjects"):
        originals = master_data.get(section) or []
        for item in content.get(section) or []:
            if not isinstance(item, dict) or not isinstance(item.get("index"), int):
                continue
            index = item["index"]
            if not 0 <= index < len(originals) or not isinstance(
                originals[index], dict
            ):
                continue
            source_rows = _prompt_rows(originals[index])
            for row_index, row in enumerate(item.get("description") or []):
                if not isinstance(row, str):
                    continue
                best = max(
                    (_row_similarity(row, source) for source in source_rows),
                    default=0.0,
                )
                if best >= HEAVY_COPY_RATIO:
                    issues.append(
                        CreateCheckItem(
                            code="heavy_row_too_close",
                            severity="error",
                            path=f"{section}[{index}].description[{row_index}]",
                            detail=(
                                f"{section}[{index}] row {row_index} is "
                                f"{round(best * 100)}% the same as an original row. "
                                "Replace it with a new row built from the job "
                                "description's responsibilities and technology stack; "
                                "keep only the entry's core business."
                            ),
                        )
                    )
    return issues


def _render_problems(hard: list[CreateCheckItem]) -> str:
    return "\n".join(f"- {item.detail}" for item in hard)


# ---------------------------------------------------------------------------
# Content budget in the create prompts
# ---------------------------------------------------------------------------


def budget_row_targets(
    budget: ContentBudget | None,
    skeleton: list[dict[str, Any]],
    fallback: list[int],
    cap: int | None,
) -> list[int]:
    """Row count to write for each skeleton entry.

    The content budget's target wins over the style sample's count (``fallback``): the
    sample only drives tone and per-line length. An entry the budget has nothing for
    (it has no rows to measure, or it is condensed) keeps the sample's count. A
    user's per-entry cap always applies.
    """
    targets: list[int] = []
    for position, entry in enumerate(skeleton):
        planned = (
            budget.entry(f"workExperience[{entry['index']}].description")
            if budget is not None
            else None
        )
        if planned is not None and planned.current_rows > 0:
            target = planned.target_rows
        else:
            target = fallback[position] if position < len(fallback) else 1
        if cap is not None:
            target = min(target, cap)
        targets.append(max(1, target))
    return targets


def render_create_budget(
    budget: ContentBudget | None, cap: int | None, business_layout: bool = False
) -> str:
    """The ``{length_budget}`` text of the create prompt, padded with blank lines.

    With ``business_layout`` the paragraph rules are always in it, even when no budget
    could be planned.
    """
    block = render_budget_block(budget, create_mode=True) if budget is not None else ""
    if not block:
        block = (
            "CONTENT BUDGET: no layout measurement is available. Write each entry "
            "with the number of rows listed above (plus or minus one) and keep every "
            "row within two lines."
        )
        if business_layout:
            block = "\n".join(
                [
                    "CONTENT BUDGET: no layout measurement is available. Write each "
                    "entry with the number of paragraphs listed above (plus or minus "
                    "one).",
                    *business_layout_rules(create_mode=True),
                ]
            )
    if cap is not None:
        block += f"\nWrite at most {cap} bullets per entry."
    return f"\n{block}\n"


def page_gap_problems(
    layout: LayoutMeasurement, status: str, target_pages: float
) -> str:
    """The page gap as the problem text of the create repair prompt."""
    now = (
        f"The resume runs to {layout.pages} page(s) and the last page is "
        f"{round(layout.last_page_fill * 100)}% full. The target is "
        f"{format_pages(target_pages)} page(s), which is a last page between "
        f"{fill_window_text(target_pages)} full."
    )
    if status == "over":
        return f"- {now} It is too long: shorten the work rows so it fits."
    return f"- {now} It is too short: write more rows under the existing entries."


def _planned_project_targets(
    budget: ContentBudget | None,
    skeleton: list[dict[str, Any]],
    targets: list[int],
) -> dict[int, int] | None:
    """Project row counts to check, only when a balance planned them."""
    if budget is None or budget.work_share is None:
        return None
    return {p["index"]: t for p, t in zip(skeleton, targets, strict=True)}


def content_from_data(data: dict[str, Any], *, heavy: bool = False) -> dict[str, Any]:
    """A resume as the create prompt's draft JSON (result rows get a "-> " prefix).

    With ``heavy`` the work entries carry no title (they keep their own) and the
    personal projects with rows are listed too.
    """
    work: list[dict[str, Any]] = []
    for index, entry in enumerate(data.get("workExperience") or []):
        if not isinstance(entry, dict):
            continue
        item: dict[str, Any] = {"index": index, "description": _prompt_rows(entry)}
        if not heavy:
            item = {
                "index": index,
                "title": str(entry.get("title") or ""),
                "description": item["description"],
            }
        work.append(item)
    additional = data.get("additional") or {}
    skills = [s for s in additional.get("technicalSkills") or [] if isinstance(s, str)]
    personal = data.get("personalInfo") or {}
    content: dict[str, Any] = {
        "title": str(personal.get("title") or ""),
        "summary": str(data.get("summary") or ""),
        "workExperience": work,
        "technicalSkills": skills,
    }
    if heavy:
        content["personalProjects"] = [
            {"index": project["index"], "description": _prompt_rows(entry)}
            for project in build_project_skeleton(data)
            for entry in [data["personalProjects"][project["index"]]]
        ]
    return content


async def repair_created_length(
    *,
    data: dict[str, Any],
    layout: LayoutMeasurement,
    status: str,
    target_pages: float,
    profile: StyleProfile,
    sample_text: str,
    job_description: str,
    job_keywords: dict[str, Any],
    language: str,
    max_bullets_per_entry: int | None,
    description_format: str,
    business_layout: bool = False,
    heavy: bool = False,
    work_share: int | None = None,
) -> dict[str, Any] | None:
    """One length-fit round for a created resume: the create repair prompt with the
    page gap as the problem.

    Rewrites the work entries (expanding under every existing company when the resume
    is short, condensing when it is long) with a fresh content budget planned on the
    measured layout of ``data``. Returns the new resume, or None when the draft copies
    the style sample. The Additional section stays as it was in ``data``.
    """
    from app.services.refiner import _extract_all_text

    budget = plan_budget(
        data,
        layout,
        target_pages,
        job_keywords=job_keywords,
        description_format=description_format,
        business_layout=business_layout,
        work_share=work_share,
        max_rows_per_entry=max_bullets_per_entry,
    )
    if budget.work_share is not None:
        data = budget.apply_drops(data)  # the targets count rows after the drops
    skeleton = build_work_skeleton(data)
    expected_indices = {entry["index"] for entry in skeleton}
    current_rows = [
        max(1, len(data["workExperience"][entry["index"]].get("description") or []))
        for entry in skeleton
    ]
    targets = budget_row_targets(budget, skeleton, current_rows, max_bullets_per_entry)
    same_language = profile.language == language
    sanitized_jd = _sanitize_user_input(job_description)
    problems = page_gap_problems(layout, status, target_pages)
    block = render_budget_block(budget, create_mode=True)
    if block:
        problems = f"{problems}\n{block}"

    project_skeleton = rewritten_project_skeleton(data, budget, heavy=heavy)
    project_indices = {project["index"] for project in project_skeleton}
    project_counts = project_row_targets(
        data, project_skeleton, max_bullets_per_entry, budget
    )

    def validator(result: dict[str, Any]) -> dict[str, Any]:
        return _validate_created_shape(
            result,
            expected_indices,
            heavy=heavy,
            expected_project_indices=project_indices,
        )

    style_rules = (
        render_style_rules(
            profile,
            targets,
            same_language=same_language,
            budgeted=True,
            business_layout=business_layout,
            heavy=heavy,
        )
        or "- (no specific style rules)"
    )
    if heavy:
        prompt = HEAVY_RESUME_REPAIR_PROMPT.format(
            output_language=get_language_name(language),
            problems=problems,
            style_rules=style_rules,
            style_sample=sample_text,
            job_description=sanitized_jd,
            work_skeleton=render_heavy_work_skeleton(data, skeleton, targets),
            project_skeleton=render_project_skeleton(
                data, project_skeleton, project_counts
            ),
            master_skills=render_master_skills(data),
            previous_draft=json.dumps(
                content_from_data(data, heavy=True), ensure_ascii=False
            ),
        )
    else:
        prompt = CREATE_RESUME_REPAIR_PROMPT.format(
            output_language=get_language_name(language),
            problems=problems,
            style_rules=style_rules,
            style_sample=sample_text,
            job_description=sanitized_jd,
            work_skeleton=render_work_skeleton(skeleton, targets),
            previous_draft=json.dumps(content_from_data(data), ensure_ascii=False),
        )
        if project_skeleton:
            prompt += _projects_addendum(data, project_skeleton, project_counts)
    result = await complete_json(
        prompt=prompt,
        system_prompt="You are an expert resume writer. Output only valid JSON.",
        max_tokens=8192,
        response_validator=validator,
    )
    hard, _soft = check_created_style(
        result,
        profile,
        targets,
        jd_text=sanitized_jd,
        master_text=_extract_all_text(data),
        same_language=same_language,
        from_budget=True,
        business_layout=business_layout,
        heavy=heavy,
        project_targets=_planned_project_targets(
            budget, project_skeleton, project_counts
        ),
    )
    if any(item.code == "sample_overlap" for item in hard):
        logger.info("Create length fit: repair copied the style sample; discarded")
        return None
    merged = merge_created_content(
        data,
        result,
        role_title=str((data.get("personalInfo") or {}).get("title") or ""),
        max_bullets_per_entry=max_bullets_per_entry,
        business_layout=business_layout,
        heavy=heavy,
        project_indices=project_indices,
    )
    merged["additional"] = copy.deepcopy(data.get("additional") or {})
    return ResumeData.model_validate(merged).model_dump()


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


async def generate_created_content(
    *,
    master_data: dict[str, Any],
    job_description: str,
    job_keywords: dict[str, Any],
    sample_text: str,
    profile: StyleProfile,
    language: str,
    max_bullets_per_entry: int | None,
    budget: ContentBudget | None = None,
    business_layout: bool = False,
    heavy: bool = False,
) -> tuple[dict[str, Any], list[CreateCheckItem]]:
    """Generate create-mode content, check it, repair once if needed.

    ``heavy`` rewrites the candidate's own rows instead of writing new entries: the
    prompt shows each work entry's title and original rows and each personal
    project's rows, the work titles are kept, a row count defaults to the entry's own
    and the skills are written as at most three labeled rows.

    ``budget`` (the content budget planned on the master's layout) replaces the style
    sample's bullet counts and length rules in the prompt: its row counts are the
    targets and ``check_created_style`` compares against them. Without it the sample's
    counts apply, as before.

    ``business_layout`` writes work entries as business paragraphs: the paragraph
    rules ride in the budget text (and in the repair prompt's problem list, which has
    no budget), the style rules stop asking for a number in every row, and the row
    check counts paragraphs.

    Returns the LLM's content dict (not yet merged onto the master — call
    :func:`merge_created_content` next) and the style/grounding checks.
    """
    from app.services.refiner import _extract_all_text

    skeleton = build_work_skeleton(master_data)
    expected_indices = {entry["index"] for entry in skeleton}
    if heavy:
        own_rows = [
            max(1, len(_prompt_rows(master_data["workExperience"][entry["index"]])))
            for entry in skeleton
        ]
        targets = budget_row_targets(budget, skeleton, own_rows, max_bullets_per_entry)
    else:
        targets = budget_row_targets(
            budget,
            skeleton,
            bullet_targets(profile, len(skeleton), max_bullets_per_entry),
            max_bullets_per_entry,
        )
    project_skeleton = rewritten_project_skeleton(master_data, budget, heavy=heavy)
    project_indices = {project["index"] for project in project_skeleton}
    project_counts = project_row_targets(
        master_data, project_skeleton, max_bullets_per_entry, budget
    )
    project_targets = _planned_project_targets(budget, project_skeleton, project_counts)
    from_budget = budget is not None
    same_language = profile.language == language

    sanitized_jd = _sanitize_user_input(job_description)
    output_language = get_language_name(language)
    style_rules = render_style_rules(
        profile,
        targets,
        same_language=same_language,
        budgeted=from_budget,
        business_layout=business_layout,
        heavy=heavy,
    )
    if heavy:
        skeleton_text = render_heavy_work_skeleton(master_data, skeleton, targets)
        project_text = render_project_skeleton(
            master_data, project_skeleton, project_counts
        )
        skills_text = render_master_skills(master_data)
    else:
        skeleton_text = render_work_skeleton(skeleton, targets)
    keywords_str = _prepare_keywords_for_prompt(job_keywords)
    length_budget = render_create_budget(budget, max_bullets_per_entry, business_layout)

    def validator(result: dict[str, Any]) -> dict[str, Any]:
        return _validate_created_shape(
            result,
            expected_indices,
            heavy=heavy,
            expected_project_indices=project_indices,
        )

    if heavy:
        prompt = HEAVY_RESUME_PROMPT.format(
            output_language=output_language,
            style_rules=style_rules or "- (no specific style rules)",
            style_sample=sample_text,
            job_description=sanitized_jd,
            job_keywords=keywords_str,
            work_skeleton=skeleton_text,
            project_skeleton=project_text,
            master_skills=skills_text,
            length_budget=length_budget,
        )
    else:
        prompt = CREATE_RESUME_PROMPT.format(
            output_language=output_language,
            style_rules=style_rules or "- (no specific style rules)",
            style_sample=sample_text,
            job_description=sanitized_jd,
            job_keywords=keywords_str,
            work_skeleton=skeleton_text,
            length_budget=length_budget,
        )
    addendum = (
        _projects_addendum(master_data, project_skeleton, project_counts)
        if project_skeleton and not heavy
        else ""
    )
    prompt += addendum
    logger.info(
        "%s mode: generating %d entries, bullet targets %s, same_language=%s",
        "Heavy" if heavy else "Create",
        len(skeleton),
        targets,
        same_language,
    )
    result = await complete_json(
        prompt=prompt,
        system_prompt="You are an expert resume writer. Output only valid JSON.",
        max_tokens=8192,
        response_validator=validator,
    )

    master_text = _extract_all_text(master_data)
    hard, soft = check_created_style(
        result,
        profile,
        targets,
        jd_text=sanitized_jd,
        master_text=master_text,
        same_language=same_language,
        from_budget=from_budget,
        business_layout=business_layout,
        heavy=heavy,
        project_targets=project_targets,
    )
    if heavy:
        hard += heavy_copy_issues(result, master_data)

    logger.info(
        "Create mode first draft: %d hard, %d soft issue(s) %s",
        len(hard),
        len(soft),
        _check_codes(hard + soft),
    )
    if not hard:
        return result, soft

    logger.info("Create mode: repairing %d hard style issue(s)", len(hard))
    import json as _json

    problems = _render_problems(hard)
    if business_layout:
        # The repair prompt has no budget block: carry the paragraph rules here.
        problems = "\n".join([problems, *business_layout_rules(create_mode=True)])
    if heavy:
        repair_prompt = HEAVY_RESUME_REPAIR_PROMPT.format(
            output_language=output_language,
            problems=problems,
            style_rules=style_rules or "- (no specific style rules)",
            style_sample=sample_text,
            job_description=sanitized_jd,
            work_skeleton=skeleton_text,
            project_skeleton=project_text,
            master_skills=skills_text,
            previous_draft=_json.dumps(result, ensure_ascii=False),
        )
    else:
        repair_prompt = CREATE_RESUME_REPAIR_PROMPT.format(
            output_language=output_language,
            problems=problems,
            style_rules=style_rules or "- (no specific style rules)",
            style_sample=sample_text,
            job_description=sanitized_jd,
            work_skeleton=skeleton_text,
            previous_draft=_json.dumps(result, ensure_ascii=False),
        )
    repair_prompt += addendum
    try:
        repaired = await complete_json(
            prompt=repair_prompt,
            system_prompt="You are an expert resume writer. Output only valid JSON.",
            max_tokens=8192,
            response_validator=validator,
        )
    except Exception as e:
        logger.warning("Create mode repair call failed, keeping first draft: %s", e)
        return result, hard + soft

    hard2, soft2 = check_created_style(
        repaired,
        profile,
        targets,
        jd_text=sanitized_jd,
        master_text=master_text,
        same_language=same_language,
        from_budget=from_budget,
        business_layout=business_layout,
        heavy=heavy,
        project_targets=project_targets,
    )
    if heavy:
        # Still close to the master after the repair: a note, not another call.
        soft2 += [
            item.model_copy(update={"severity": "warning"})
            for item in heavy_copy_issues(repaired, master_data)
        ]
    checks = hard2 + soft2
    logger.info(
        "Create mode after repair: %d hard, %d soft issue(s) remain %s",
        len(hard2),
        len(soft2),
        _check_codes(checks),
    )
    checks.append(
        CreateCheckItem(
            code="repair_applied",
            severity="info",
            path=None,
            detail="The draft was regenerated once to fix style or grounding issues.",
        )
    )
    return repaired, checks
