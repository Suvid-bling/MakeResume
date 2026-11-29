"""Critique-and-rewrite loop that improves resume writing without new facts.

One pass: code rules plus an AI critic find problems; lines with a hard
finding (em dash, weak opener, no outcome) get one AI rewrite as verified
diffs; every rewrite must pass the fact check or it is dropped; the code rules
then score the result. The loop never adds bullets and never invents numbers.
"""

import copy
import json
import logging
from dataclasses import dataclass
from typing import Any

from app.ai_budget import AIOperationDeadlineExceeded
from app.ai_limits import PromptSizeError
from app.llm import complete_json, get_llm_config, get_model_name, get_safe_max_tokens
from app.prompts.templates import get_language_name
from app.prompts.writing import (
    WRITING_CRITIQUE_PROMPT,
    WRITING_HEAVY_MODE_RULE,
    WRITING_REWRITE_PROMPT,
    WRITING_RUBRIC,
)
from app.schemas.models import ImproveDiffResult, ResumeChange
from app.schemas.writing import CriticNote, WritingFinding, WritingReport
from app.services.improver import _resolve_path, _sanitize_user_input, apply_diffs
from app.services.writing_quality import (
    EM_DASH_RE,
    check_writing,
    fact_violations,
    hard_paths,
    iter_writing_units,
    outcome_covered_paths,
    path_for_original,
    scrub_em_dashes,
    writing_score,
)

logger = logging.getLogger(__name__)

# The critic and the rewrite see at most this many lines; long resumes keep
# their first lines, which carry the most recent work.
MAX_LINES = 60


@dataclass
class WritingLoopResult:
    data: dict[str, Any]
    report: WritingReport


def _validate_critique(result: dict[str, Any]) -> dict[str, Any]:
    bullets = result.get("bullets")
    if not isinstance(bullets, list):
        raise ValueError("Critique response is missing 'bullets'")
    cleaned: list[dict[str, Any]] = []
    for item in bullets:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            cleaned.append(
                {
                    "path": item["path"],
                    "no_outcome": item.get("no_outcome") is True,
                    "weak_opener": item.get("weak_opener") is True,
                    "note": str(item.get("note") or "").strip()[:240],
                }
            )
    return {"bullets": cleaned}


def _validate_rewrite(result: dict[str, Any]) -> dict[str, Any]:
    if "changes" not in result:
        raise ValueError("Rewrite response is missing 'changes'")
    return ImproveDiffResult.model_validate(
        {"changes": result["changes"], "strategy_notes": ""}
    ).model_dump()


async def critique_writing(
    data: dict[str, Any], language: str
) -> dict[str, dict[str, Any]]:
    """Ask the AI critic which lines break the rubric. Keyed by path."""
    units = list(iter_writing_units(data))[:MAX_LINES]
    if not units:
        return {}
    known = {path for path, _ in units}
    prompt = WRITING_CRITIQUE_PROMPT.format(
        rubric=WRITING_RUBRIC,
        output_language=get_language_name(language),
        bullets="\n".join(
            f"{path} | {_sanitize_user_input(text)}" for path, text in units
        ),
    )
    config = get_llm_config()
    result = await complete_json(
        prompt=prompt,
        system_prompt="You are a strict resume reviewer. Output only valid JSON.",
        max_tokens=min(
            4096, get_safe_max_tokens(get_model_name(config), config=config)
        ),
        schema_type="diff",
        response_validator=_validate_critique,
    )
    # An entry with a result row states its outcome there, so an action row in
    # it is never "no_outcome" and a result row is the outcome itself.
    covered = outcome_covered_paths(data)
    critic: dict[str, dict[str, Any]] = {}
    for item in _validate_critique(result)["bullets"]:
        if item["path"] not in known:
            continue
        if item["path"] in covered:
            item = {**item, "no_outcome": False}
        critic[item["path"]] = item
    return critic


async def rewrite_writing(
    data: dict[str, Any],
    targets: list[tuple[str, str, list[str]]],
    language: str,
    *,
    heavy: bool = False,
    style_rule: str = "",
) -> list[ResumeChange]:
    """Ask for one rewrite per target line, as verifiable replace diffs."""
    prompt = WRITING_REWRITE_PROMPT.format(
        rubric=WRITING_RUBRIC,
        output_language=get_language_name(language),
        mode_rule=(WRITING_HEAVY_MODE_RULE if heavy else "") + style_rule,
        resume=json.dumps(
            {
                key: data.get(key)
                for key in (
                    "summary",
                    "workExperience",
                    "personalProjects",
                    "additional",
                )
            },
            ensure_ascii=False,
        ),
        targets="\n".join(
            f"{path} | {', '.join(problems)} | {_sanitize_user_input(text)}"
            for path, text, problems in targets
        ),
    )
    config = get_llm_config()
    result = await complete_json(
        prompt=prompt,
        system_prompt="You are an expert resume writer. Output only valid JSON.",
        max_tokens=get_safe_max_tokens(get_model_name(config), config=config),
        schema_type="diff",
        response_validator=_validate_rewrite,
    )
    return ImproveDiffResult.model_validate(_validate_rewrite(result)).changes


def _known_terms(data: dict[str, Any], extra: list[str]) -> list[str]:
    additional = data.get("additional")
    skills = additional.get("technicalSkills") if isinstance(additional, dict) else []
    terms = [s for s in skills or [] if isinstance(s, str)] + list(extra)
    return list(dict.fromkeys(t for t in terms if t.strip()))


def _problems(
    path: str, findings: list[WritingFinding], critic: dict[str, dict[str, Any]]
) -> list[str]:
    problems = [f.rule for f in findings if f.path == path and f.severity == "hard"]
    item = critic.get(path)
    if item:
        if item["no_outcome"]:
            problems.append("no_outcome")
        if item["weak_opener"] and "weak_opener" not in problems:
            problems.append("weak_opener")
    return problems


def _scrub_row(text: str) -> str:
    return scrub_em_dashes(text) if EM_DASH_RE.search(text) else text


def scrub_resume_em_dashes(data: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``data`` with em dashes removed from the summary and every row.

    Only text that has an em dash changes (the scrub also squeezes blanks and trims,
    which would touch rows that are fine).
    """
    current = copy.deepcopy(data)
    summary = current.get("summary")
    if isinstance(summary, str):
        current["summary"] = _scrub_row(summary)
    for section in ("workExperience", "personalProjects"):
        entries = current.get(section)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            rows = entry.get("description") if isinstance(entry, dict) else None
            if isinstance(rows, list):
                entry["description"] = [
                    _scrub_row(row) if isinstance(row, str) else row for row in rows
                ]
    return current


def _code_only_result(data: dict[str, Any], language: str) -> WritingLoopResult:
    """The business-layout writing pass: code rules only, no AI call.

    Em dashes (the one hard rule left) are removed by code, so nothing is left for a
    rewrite, and the AI critic is skipped: work entries are paragraphs whose result
    is optional, which the critic's "no outcome" and "weak opener" checks would fight.
    """
    current = scrub_resume_em_dashes(data)
    findings = check_writing(current, language, business_layout=True)
    report = WritingReport(
        score=writing_score(current, findings),
        findings=findings,
        critic_notes=[],
        rewritten_paths=[],
        rejected_rewrites=0,
    )
    return WritingLoopResult(data=current, report=report)


async def run_writing_loop(
    data: dict[str, Any],
    *,
    language: str,
    rewrite: bool = True,
    heavy: bool = False,
    style_rule: str = "",
    known_terms: list[str] | None = None,
    progress: dict[str, str] | None = None,
    raise_errors: bool = False,
    business_layout: bool = False,
) -> WritingLoopResult:
    """Critique ``data`` and rewrite the lines with hard findings once.

    By default a failed AI call never fails the caller: the loop keeps the
    data it had and reports what the code rules found. ``raise_errors`` makes
    the failure propagate instead (the standalone action reports it).

    ``business_layout`` makes the pass code-only (see ``_code_only_result``): no
    critique call, no rewrite call.
    """
    if business_layout:
        return _code_only_result(data, language)
    current = copy.deepcopy(data)
    findings = check_writing(current, language)
    critic: dict[str, dict[str, Any]] = {}
    if progress is not None:
        progress["stage"] = "critique_writing"
    try:
        critic = await critique_writing(current, language)
    except (AIOperationDeadlineExceeded, PromptSizeError):
        raise
    except Exception as e:
        if raise_errors:
            raise
        logger.warning("Writing critique failed, using code rules only: %s", e)

    targets: list[tuple[str, str, list[str]]] = []
    texts = dict(iter_writing_units(current))
    candidate_paths = hard_paths(findings) + [
        path
        for path, item in critic.items()
        if item["no_outcome"] or item["weak_opener"]
    ]
    for path in list(dict.fromkeys(candidate_paths))[:MAX_LINES]:
        problems = _problems(path, findings, critic)
        if problems and path in texts:
            targets.append((path, texts[path], problems))

    rewritten: list[str] = []
    rejected = 0
    if rewrite and targets:
        if progress is not None:
            progress["stage"] = "rewrite_writing"
        terms = _known_terms(current, known_terms or [])
        target_paths = {path for path, _, _ in targets}
        try:
            changes = await rewrite_writing(
                current, targets, language, heavy=heavy, style_rule=style_rule
            )
        except (AIOperationDeadlineExceeded, PromptSizeError):
            raise
        except Exception as e:
            if raise_errors:
                raise
            logger.warning("Writing rewrite failed, keeping the critiqued text: %s", e)
            changes = []
        accepted: list[ResumeChange] = []
        for change in changes:
            change = change.model_copy(
                update={
                    "path": path_for_original(current, change.original, change.path)
                }
            )
            if (
                change.action != "replace"
                or change.path not in target_paths
                or not isinstance(change.value, str)
                or any(c.path == change.path for c in accepted)
            ):
                rejected += 1
                continue
            before, resolved = _resolve_path(current, change.path)
            after = scrub_em_dashes(change.value)
            if not resolved or not isinstance(before, str) or not after:
                rejected += 1
                continue
            violations = fact_violations(before, after, known_terms=terms)
            if violations:
                logger.info(
                    "Writing rewrite dropped at %s: %s", change.path, violations
                )
                rejected += 1
                continue
            accepted.append(change.model_copy(update={"value": after}))
        if accepted:
            current, applied, refused = apply_diffs(current, accepted)
            rewritten = [change.path for change in applied]
            rejected += len(refused)

    final_findings = check_writing(current, language)
    notes = [
        CriticNote(path=path, note=item["note"])
        for path, item in critic.items()
        if item["note"] and path not in rewritten
    ]
    report = WritingReport(
        score=writing_score(current, final_findings),
        findings=final_findings,
        critic_notes=notes,
        rewritten_paths=rewritten,
        rejected_rewrites=rejected,
    )
    return WritingLoopResult(data=current, report=report)


def finalized_writing_report(
    report: WritingReport | None,
    data: dict[str, Any],
    language: str,
    baseline: dict[str, Any] | None = None,
    *,
    business_layout: bool = False,
) -> WritingReport:
    """Rescore ``data`` (after the preservation layer) and add the baseline score.

    Keeps the loop's critic notes and rewrite counts; ``report`` is None when
    the loop did not run, and then only the code rules report.
    """
    findings = check_writing(data, language, business_layout=business_layout)
    before = (
        writing_score(
            baseline, check_writing(baseline, language, business_layout=business_layout)
        )
        if baseline is not None
        else None
    )
    base = report or WritingReport()
    return base.model_copy(
        update={
            "score": writing_score(data, findings),
            "findings": findings,
            "before_score": before,
        }
    )
