"""Content budget: how many lines each work entry gets, planned before generation.

With a requested work / projects balance (``work_share``) the project entries are
planned too, so the two sections split the description lines as asked.

Pure code, no LLM. ``plan_budget`` takes one measured render of the resume
(``LayoutMeasurement``) and turns the gap to the page target into a target row and
line count per work entry. ``render_budget_block`` turns that plan into the text that
goes into the first generation prompt, so expanding, condensing and splitting rows
into action and result rows happen in that same call.
"""

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from app.services.bullet_selector import (
    BulletKey,
    bullet_path,
    drop_bullets,
    iter_bullet_rows,
    trim_order,
)
from app.services.business_layout import is_laid_out
from app.services.page_fit import (
    FULL_PAGE_GOAL,
    LayoutMeasurement,
    classify_fill,
    fill_window_text,
    format_pages,
    page_goal,
    row_text_key,
)
from app.services.text_match import is_cjk_text, keyword_in_text

logger = logging.getLogger(__name__)

BudgetMode = Literal["keep", "expand", "condense", "restructure"]
BudgetStatus = Literal["fit", "over", "under", "unlimited"]

# Where a full last page should end after the rewrite (inside the 90% to 100% tolerance).
# A half-page target (1.5 pages) aims at its own share instead (``page_goal``).
TARGET_FILL = FULL_PAGE_GOAL
# A line is planned a little shorter than it measured, so a row at its cap still fits.
LINE_SAFETY = 0.9
ACTION_MAX_LINES = 2
RESULT_MAX_LINES = 1
# Expanding adds at most max(EXPAND_MIN_ROWS, EXPAND_SHARE of the existing rows) rows.
EXPAND_MIN_ROWS = 3
EXPAND_SHARE = 0.5
# Condensing removes at most this share of an entry's rows; deeper cuts drop bullets.
CONDENSE_ROW_SHARE = 0.4
MIN_ROWS = 1
# Share of an entry's rows that become result rows in the text format.
RESULT_ROW_SHARE = 0.4
# Rows may land this far from the target row count (matches the +-1 style check).
ROW_TOLERANCE = 1
# Business layout: one paragraph per business, 2 to 3 lines each. A paragraph count is
# the entry's target lines over PARAGRAPH_LINES (2.5, the middle of 2 to 3).
PARAGRAPH_LINES = 2.5
PARAGRAPH_MAX_LINES = 3

WORK_SECTION = "workExperience"
PROJECT_SECTION = "personalProjects"
# A requested work / projects balance may add more rows to an entry than the page
# target alone would: max(BALANCE_MIN_NEW_ROWS, BALANCE_NEW_ROW_SHARE of its rows).
BALANCE_MIN_NEW_ROWS = 6
BALANCE_NEW_ROW_SHARE = 2.0

# Used when the page has no measurement to learn from.
DEFAULT_LINE_UNITS = {False: 16, True: 36}
DEFAULT_LINES_PER_PAGE = 50.0
MIN_LINE_UNITS = 4

_JOB_TERM_KEYS = ("required_skills", "preferred_skills", "keywords")
_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_PRESENT_RE = re.compile(
    r"present|current|now|至今|现在|現在|目前|현재|actuel|actual|presente|heute",
    re.IGNORECASE,
)
_WORK_PATH_RE = re.compile(r"^workExperience\[(\d+)\]\.description$")


def count_units(text: str, cjk: bool) -> int:
    """Length of a row in the unit the budget uses: characters for CJK text, words
    for everything else. Matches the layout probe's ``countUnits``."""
    plain = row_text_key(text)
    if cjk:
        return len("".join(plain.split()))
    return len(plain.split())


@dataclass(frozen=True)
class EntryBudget:
    """The plan for one work or project entry. Counts are after ``drops``."""

    path: str  # workExperience[i].description or personalProjects[i].description
    entry_index: int
    label: str
    mode: BudgetMode
    current_rows: int
    current_lines: int
    target_rows: int
    target_lines: int
    min_rows: int
    max_rows: int
    result_rows: int  # result rows wanted in the entry (0 = none needed)
    cjk: bool
    line_units: int  # words or characters that fill one line
    action_max_units: int  # an action row: at most ACTION_MAX_LINES lines
    result_max_units: int  # a result row: at most RESULT_MAX_LINES line
    weight: float
    dropped_rows: tuple[int, ...] = ()  # source row indexes removed before rewriting

    @property
    def section(self) -> str:
        return self.path.split("[", 1)[0]

    @property
    def unit(self) -> str:
        return "characters" if self.cjk else "words"

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "label": self.label,
            "mode": self.mode,
            "current_rows": self.current_rows,
            "current_lines": self.current_lines,
            "target_rows": self.target_rows,
            "target_lines": self.target_lines,
            "min_rows": self.min_rows,
            "max_rows": self.max_rows,
            "result_rows": self.result_rows,
            "unit": self.unit,
            "line_units": self.line_units,
            "action_max_units": self.action_max_units,
            "result_max_units": self.result_max_units,
            "dropped_rows": list(self.dropped_rows),
        }


@dataclass(frozen=True)
class ContentBudget:
    """What the page needs and how each work entry should change to supply it."""

    target_pages: float | None
    status: BudgetStatus
    pages: int
    last_page_fill: float
    text_format: bool
    delta_lines: int  # lines the rewrite has to add (+) or remove (-)
    planned_lines: int  # what the entries below cover of delta_lines
    lines_per_page: float
    reliable: bool  # False when the layout probe gave no line measurements
    entries: tuple[EntryBudget, ...] = ()
    drops: tuple[BulletKey, ...] = ()  # bullets to drop first (40% rule)
    line_units: dict[bool, int] = field(default_factory=dict)  # cjk -> units per line
    # Work entries are written as business paragraphs (one row per business, the
    # result at the end of the paragraph): "rows" below then mean paragraphs, no result
    # rows are asked for and a paragraph may take PARAGRAPH_MAX_LINES lines.
    business_layout: bool = False
    # The requested work experience percentage of the description lines. Set only when
    # project entries were planned alongside the work entries; None otherwise.
    work_share: int | None = None

    def planned_project_indexes(self) -> set[int]:
        """``personalProjects`` indexes whose rows have to be rewritten."""
        return {
            item.entry_index
            for item in self.entries
            if item.section == PROJECT_SECTION and item.mode != "keep"
        }

    @property
    def shortfall_lines(self) -> int:
        """Lines the plan could not cover (entry limits reached)."""
        return self.delta_lines - self.planned_lines

    def entry(self, path: str) -> EntryBudget | None:
        for item in self.entries:
            if item.path == path:
                return item
        return None

    def budgeted_paths(self) -> set[str]:
        """Description paths a ``rewrite_rows`` change may target."""
        return {item.path for item in self.entries if item.mode != "keep"}

    def apply_drops(self, data: dict[str, Any]) -> dict[str, Any]:
        """The resume without the bullets the plan drops first. The plan's paths and
        row counts refer to this version."""
        return drop_bullets(data, list(self.drops)) if self.drops else data

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "target_pages": self.target_pages,
            "status": self.status,
            "pages": self.pages,
            "last_page_fill": round(self.last_page_fill, 3),
            "text_format": self.text_format,
            "delta_lines": self.delta_lines,
            "planned_lines": self.planned_lines,
            "lines_per_page": round(self.lines_per_page, 1),
            "reliable": self.reliable,
            "drops": [bullet_path(*key) for key in self.drops],
            "entries": [item.to_dict() for item in self.entries],
        }
        if self.business_layout:
            result["business_layout"] = True
        if self.work_share is not None:
            result["work_share"] = self.work_share
        return result


@dataclass
class _Work:
    """One work or project entry while the plan is built."""

    index: int
    label: str
    rows: list[str]
    styles: list[str]
    lines: list[int]
    scores: list[float]
    kept: list[int]  # source row index of each kept row
    cjk: bool
    line_units: int
    weight: float
    section: str = WORK_SECTION

    @property
    def total_lines(self) -> int:
        return sum(self.lines)

    @property
    def result_count(self) -> int:
        return sum(1 for style in self.styles if style == "result")


def _job_terms(job_keywords: dict[str, Any] | None) -> set[str]:
    terms: set[str] = set()
    for key in _JOB_TERM_KEYS:
        values = (job_keywords or {}).get(key)
        if isinstance(values, list):
            terms.update(
                v.strip().lower() for v in values if isinstance(v, str) and v.strip()
            )
    return terms


def _keyword_scores(
    data: dict[str, Any], job_keywords: dict[str, Any] | None
) -> dict[BulletKey, float]:
    """Fallback relevance: 20 points per distinct job term in a bullet, capped at 100."""
    terms = _job_terms(job_keywords)
    return {
        key: float(min(100, 20 * sum(1 for t in terms if keyword_in_text(t, text))))
        for key, text, _entry in iter_bullet_rows(data)
    }


def _end_year(years: Any) -> int | None:
    text = str(years or "")
    if _PRESENT_RE.search(text):
        return 9999
    found = [int(match.group(0)) for match in _YEAR_RE.finditer(text)]
    return max(found) if found else None


def _recency_ranks(entries: list[tuple[int, dict[str, Any]]]) -> dict[int, int]:
    """0 for the most recent entry. Uses the end year when entries carry one, else the
    list order (resumes list the latest role first)."""
    ends = {index: _end_year(entry.get("years")) for index, entry in entries}
    if not any(value is not None for value in ends.values()):
        return {index: rank for rank, (index, _entry) in enumerate(entries)}
    ordered = sorted(ends, key=lambda i: (-(ends[i] or 0), i))
    return {index: rank for rank, index in enumerate(ordered)}


def _entry_label(entry: dict[str, Any], section: str = WORK_SECTION) -> str:
    work = section == WORK_SECTION
    keys = ("title", "company") if work else ("role", "name")
    parts = [str(entry.get(key) or "").strip() for key in keys]
    return " @ ".join(p for p in parts if p) or ("work entry" if work else "project")


def _row_style(styles: Any, index: int) -> str:
    if isinstance(styles, list) and index < len(styles):
        style = styles[index]
        if style in ("bullet", "result", "plain"):
            return str(style)
    return "bullet"


def _line_units_for(layout: LayoutMeasurement) -> dict[bool, int]:
    """Units that fill one planned line, for CJK and for other text."""
    result: dict[bool, int] = {}
    for cjk in (False, True):
        capacity = layout.capacity(cjk)
        if capacity is None:
            # No row wraps: the longest single-line row is a lower bound.
            singles = [
                row.units for row in layout.rows if row.cjk == cjk and row.lines == 1
            ]
            capacity = float(max(singles)) if singles else None
        if capacity is None or capacity <= 0:
            result[cjk] = DEFAULT_LINE_UNITS[cjk]
        else:
            result[cjk] = max(MIN_LINE_UNITS, int(capacity * LINE_SAFETY))
    return result


def _collect_entries(
    data: dict[str, Any],
    layout: LayoutMeasurement,
    scores: dict[BulletKey, float],
    line_units: dict[bool, int],
    dropped: set[BulletKey],
    section: str = WORK_SECTION,
) -> list[_Work]:
    entries = data.get(section)
    if not isinstance(entries, list):
        return []
    candidates = [
        (index, entry)
        for index, entry in enumerate(entries)
        if isinstance(entry, dict)
        and isinstance(entry.get("description"), list)
        and not entry.get("condensed")
        # A project with no rows has nothing to lengthen truthfully.
        and (section == WORK_SECTION or entry["description"])
    ]
    ranks = _recency_ranks(candidates)
    measured = layout.rows_by_path()
    default_cjk = is_cjk_text(
        " ".join(str(row) for _i, e in candidates for row in e["description"])
    )
    work: list[_Work] = []
    for index, entry in candidates:
        description = entry["description"]
        path = f"{section}[{index}].description"
        entry_cjk = is_cjk_text(" ".join(str(row) for row in description))
        entry_cjk = entry_cjk if description else default_cjk
        units = line_units[entry_cjk]
        rows: list[str] = []
        styles: list[str] = []
        lines: list[int] = []
        row_scores: list[float] = []
        kept: list[int] = []
        for j, raw in enumerate(description):
            if (section, index, j) in dropped:
                continue
            text = str(raw)
            found = measured.get(f"{path}[{j}]")
            if found is not None:
                row_lines = max(1, found.lines)
            else:
                row_lines = max(1, math.ceil(count_units(text, entry_cjk) / units))
            rows.append(text)
            styles.append(_row_style(entry.get("descriptionStyles"), j))
            lines.append(row_lines)
            row_scores.append(scores.get((section, index, j), 0.0))
            kept.append(j)
        relevance = sum(row_scores) / len(row_scores) if row_scores else 0.0
        weight = (20.0 + relevance) / (1.0 + 0.35 * ranks[index])
        work.append(
            _Work(
                index=index,
                label=_entry_label(entry, section),
                section=section,
                rows=rows,
                styles=styles,
                lines=lines,
                scores=row_scores,
                kept=kept,
                cjk=entry_cjk,
                line_units=units,
                weight=weight,
            )
        )
    return work


def _cut_capacity(work: _Work) -> int:
    """Most lines a condense can remove: every row shortened to one line, and at most
    CONDENSE_ROW_SHARE of the rows removed (never below MIN_ROWS)."""
    rows = len(work.lines)
    if rows == 0:
        return 0
    removable = min(int(rows * CONDENSE_ROW_SHARE + 1e-9), rows - MIN_ROWS)
    return max(0, work.total_lines - (rows - max(0, removable)))


def _allocate_cut(works: list[_Work], need: int) -> tuple[dict[int, int], int]:
    """Spread ``need`` lines over entries, least relevant and oldest first, one line at
    a time (largest ``lines / weight / (taken + 1)`` first). Returns (lines per entry,
    lines left uncovered)."""
    caps = {w.index: _cut_capacity(w) for w in works}
    taken = {w.index: 0 for w in works}
    remaining = need
    while remaining > 0:
        best: _Work | None = None
        best_key: tuple[float, int] | None = None
        for work in works:
            if taken[work.index] >= caps[work.index]:
                continue
            key = (work.total_lines / work.weight / (taken[work.index] + 1), work.index)
            if best_key is None or key > best_key:
                best, best_key = work, key
        if best is None:
            break
        taken[best.index] += 1
        remaining -= 1
    return taken, remaining


def _new_row_limit(work: _Work, balancing: bool, max_rows: int | None) -> int:
    """Most rows an expand may add to one entry."""
    if not balancing:
        return max(EXPAND_MIN_ROWS, math.ceil(len(work.lines) * EXPAND_SHARE))
    limit = max(
        BALANCE_MIN_NEW_ROWS, math.ceil(len(work.lines) * BALANCE_NEW_ROW_SHARE)
    )
    if max_rows is not None:  # the user's per-entry bullet cap
        limit = min(limit, max(0, max_rows - len(work.lines)))
    return limit


def _allocate_add(
    works: list[_Work],
    need: int,
    *,
    balancing: bool = False,
    max_rows: int | None = None,
) -> tuple[dict[int, tuple[int, int]], int]:
    """Spread ``need`` extra lines over entries, most relevant and recent first.

    First as new rows (at most max(3, 50% of the entry's rows) each), then by
    lengthening one-line action rows to two lines. Returns ({entry: (new rows, extra
    lines)}, lines left uncovered)."""
    added: dict[int, list[int]] = {w.index: [0, 0] for w in works}  # rows, lines
    remaining = need

    def row_cost(work: _Work) -> int:
        if not work.lines:
            return ACTION_MAX_LINES
        mean = work.total_lines / len(work.lines)
        return max(RESULT_MAX_LINES, min(ACTION_MAX_LINES, round(mean)))

    while remaining > 0:
        best: _Work | None = None
        best_key: tuple[float, int] | None = None
        for work in works:
            if added[work.index][0] >= _new_row_limit(work, balancing, max_rows):
                continue
            key = (work.weight / (added[work.index][0] + 1), -work.index)
            if best_key is None or key > best_key:
                best, best_key = work, key
        if best is None:
            break
        lines = min(row_cost(best), remaining)
        added[best.index][0] += 1
        added[best.index][1] += lines
        remaining -= lines

    slack = {
        w.index: sum(
            1
            for style, n in zip(w.styles, w.lines, strict=True)
            if style != "result" and n < ACTION_MAX_LINES
        )
        for w in works
    }
    grown = {w.index: 0 for w in works}
    while remaining > 0:
        best = None
        best_key = None
        for work in works:
            if grown[work.index] >= slack[work.index]:
                continue
            key = (work.weight / (grown[work.index] + 1), -work.index)
            if best_key is None or key > best_key:
                best, best_key = work, key
        if best is None:
            break
        grown[best.index] += 1
        remaining -= 1
    result = {
        w.index: (added[w.index][0], added[w.index][1] + grown[w.index]) for w in works
    }
    return result, remaining


def paragraph_count(lines: int) -> int:
    """Business paragraphs that fill ``lines`` display lines (2 to 3 lines each, so
    2.5 on average; at least one). 1 line is 1 paragraph, 4 lines 2, 10 lines 4."""
    return max(MIN_ROWS, math.floor(lines / PARAGRAPH_LINES + 0.5))


def _work_laid_out(work: _Work) -> bool:
    """True when the entry already is business paragraphs.

    Paragraphs and ordinary bullets share the ``bullet`` style, so the text check
    (no arrows, markers or line breaks) is not enough: the entry must also have no
    more rows than its lines make paragraphs. Six one-line bullets are not paragraphs.
    """
    if len(work.rows) > paragraph_count(work.total_lines):
        return False
    return is_laid_out({"description": work.rows, "descriptionStyles": work.styles})


def _wanted_result_rows(work: _Work, target_rows: int, text_format: bool) -> int:
    existing = work.result_count
    if not text_format or target_rows < 2:
        return existing
    return max(
        existing, min(target_rows - 1, max(1, round(target_rows * RESULT_ROW_SHARE)))
    )


def _entry_budget(
    work: _Work,
    *,
    mode: BudgetMode,
    target_rows: int,
    target_lines: int,
    text_format: bool,
    dropped: tuple[int, ...],
    result_rows: int | None = None,
    business_layout: bool = False,
) -> EntryBudget:
    units = work.line_units
    if business_layout:
        # One paragraph per business: the row count follows from the line target.
        target_rows = paragraph_count(target_lines)
        result_rows = 0
    target_rows = max(MIN_ROWS, target_rows)
    if result_rows is None:
        result_rows = _wanted_result_rows(work, target_rows, text_format)
    return EntryBudget(
        path=f"{work.section}[{work.index}].description",
        entry_index=work.index,
        label=work.label,
        mode=mode,
        current_rows=len(work.rows),
        current_lines=work.total_lines,
        target_rows=target_rows,
        target_lines=max(0, target_lines),
        min_rows=max(MIN_ROWS, target_rows - ROW_TOLERANCE),
        max_rows=target_rows + ROW_TOLERANCE,
        result_rows=result_rows,
        cjk=work.cjk,
        line_units=units,
        action_max_units=units
        * (PARAGRAPH_MAX_LINES if business_layout else ACTION_MAX_LINES),
        result_max_units=0 if business_layout else units * RESULT_MAX_LINES,
        weight=round(work.weight, 3),
        dropped_rows=dropped,
    )


def _estimated_lines(
    key: BulletKey, text: str, layout: LayoutMeasurement, line_units: dict[bool, int]
) -> int:
    found = layout.rows_by_path().get(bullet_path(*key))
    if found is not None:
        return max(1, found.lines)
    cjk = is_cjk_text(text)
    return max(1, math.ceil(count_units(text, cjk) / line_units[cjk]))


def _drop_and_cut(
    data: dict[str, Any],
    layout: LayoutMeasurement,
    scores: dict[BulletKey, float],
    line_units: dict[bool, int],
    need: int,
    order: list[BulletKey],
    section: str,
) -> tuple[list[_Work], list[BulletKey], dict[int, int], int, int]:
    """Condense ``section`` by ``need`` lines, dropping bullets in ``order`` while
    condensing alone cannot cover it.

    Returns (entries after the drops, drops, lines cut per entry, lines of ``need``
    the drops did not free, lines nothing could cover)."""
    texts = {key: text for key, text, _entry in iter_bullet_rows(data)}
    drops: list[BulletKey] = []
    dropped: set[BulletKey] = set()
    remaining = need
    while True:
        works = _collect_entries(data, layout, scores, line_units, dropped, section)
        cut, shortfall = _allocate_cut(works, remaining)
        if shortfall <= 0:
            break
        key = next((k for k in order if k not in dropped), None)
        if key is None:
            break
        dropped.add(key)
        drops.append(key)
        freed = _estimated_lines(key, texts.get(key, ""), layout, line_units)
        remaining = max(0, remaining - freed)
    return works, drops, cut, remaining, shortfall


def _split_need(
    sections: dict[str, list[_Work]],
    need: int,
    work_share: int,
    max_rows: int | None,
) -> dict[str, int]:
    """Lines each section should gain (+) or lose (-) so work experience ends up with
    ``work_share`` percent of the description lines while the page still gets ``need``
    lines. A section that cannot reach its share passes the rest to the other one."""
    current = {s: sum(w.total_lines for w in ws) for s, ws in sections.items()}
    total = max(0, sum(current.values()) + need)
    work_target = round(total * work_share / 100)
    wanted = {
        WORK_SECTION: work_target - current[WORK_SECTION],
        PROJECT_SECTION: total - work_target - current[PROJECT_SECTION],
    }
    low = {
        s: -sum(max(0, w.total_lines - MIN_ROWS) for w in ws)
        for s, ws in sections.items()
    }
    unbounded = 10_000
    high = {
        s: unbounded
        - _allocate_add(ws, unbounded, balancing=True, max_rows=max_rows)[1]
        for s, ws in sections.items()
    }
    got = {s: min(high[s], max(low[s], wanted[s])) for s in sections}
    for section in sections:
        leftover = need - sum(got.values())
        got[section] = min(high[section], max(low[section], got[section] + leftover))
    return got


def section_split(
    data: dict[str, Any], layout: LayoutMeasurement | None = None
) -> int | None:
    """Work experience's percentage of the work and project description lines.

    Lines are the measured ones when ``layout`` has them, else estimates. None when
    either section has no rows."""
    layout = layout or LayoutMeasurement(pages=0, last_page_fill=0.0)
    line_units = _line_units_for(layout)
    totals = {
        section: sum(
            w.total_lines
            for w in _collect_entries(data, layout, {}, line_units, set(), section)
        )
        for section in (WORK_SECTION, PROJECT_SECTION)
    }
    if not all(totals.values()):
        return None
    return round(100 * totals[WORK_SECTION] / sum(totals.values()))


def plan_budget(
    data: dict[str, Any],
    layout: LayoutMeasurement,
    target_pages: float | None,
    *,
    scores: dict[BulletKey, float] | None = None,
    job_keywords: dict[str, Any] | None = None,
    description_format: str = "bullet",
    adjust_lines: int = 0,
    business_layout: bool = False,
    work_share: int | None = None,
    max_rows_per_entry: int | None = None,
) -> ContentBudget:
    """Plan each work entry's length from one measured render.

    ``layout`` is a measurement of ``data`` rendered with the resume's own settings.
    ``scores`` is the bullet relevance (0 to 100); without it, job-keyword overlap is
    used. ``adjust_lines`` is what steps outside the rewrite will add (+) or remove (-)
    first, such as dropping skills.

    The target is a last page about ``TARGET_FILL`` full, or about half full for a
    half-page target such as 1.5 (``page_goal``). A resume already inside the
    tolerance (``fill_window``) keeps its length. Over the target, entries are condensed;
    when that would cut more than 40% of an entry's rows, the least relevant bullets
    are dropped first (``ContentBudget.drops``, applied by ``apply_drops``). Under it,
    entries are expanded within ``EXPAND_MIN_ROWS`` / ``EXPAND_SHARE``. With no page
    target (unlimited) every entry keeps its current length.

    In the text format, entries without a result row are marked ``restructure`` (split
    sentences into an action row plus a result row) when nothing else changes them.

    With ``business_layout`` every entry is planned as business paragraphs instead: no
    result rows are asked for, a row may take ``PARAGRAPH_MAX_LINES`` lines, the row
    target is the line target over ``PARAGRAPH_LINES`` (``paragraph_count``), and an
    entry that is not paragraphs yet is marked ``restructure`` when nothing else
    changes it. Entries already written as paragraphs stay ``keep``.

    With ``work_share`` (10 to 90) and both work entries and projects with rows, the
    project entries are planned too: work experience gets that percentage of the description lines and
    projects the rest, on top of the page target (``_split_need``), even on a page that
    already fits. ``max_rows_per_entry`` bounds the rows that balancing may add.
    Business paragraphs apply to work entries only.
    """
    text_format = description_format == "text"
    scores = scores if scores is not None else _keyword_scores(data, job_keywords)
    reliable = (
        layout.probe_ok and layout.line_height_px > 0 and layout.page_height_px > 0
    )
    # Lines that fit on ONE page. ``content_height_px`` is the whole resume (it grows
    # with every page), so it cannot be used here.
    lines_per_page = (
        layout.page_height_px / layout.line_height_px
        if reliable
        else DEFAULT_LINES_PER_PAGE
    )
    line_units = _line_units_for(layout)

    if target_pages is None:
        status: BudgetStatus = "unlimited"
        need = 0
    else:
        status = classify_fill(layout.pages, layout.last_page_fill, target_pages)
        need = 0
        if status != "fit":
            used = (layout.pages - 1) + layout.last_page_fill
            gap = page_goal(target_pages) - used
            need = round(gap * lines_per_page) - adjust_lines
            if status == "over":
                need = min(need, -1)
            elif status == "under":
                need = max(need, 1)

    sections = {WORK_SECTION: _collect_entries(data, layout, scores, line_units, set())}
    if work_share is not None and sections[WORK_SECTION]:
        projects = _collect_entries(
            data, layout, scores, line_units, set(), PROJECT_SECTION
        )
        if projects:
            sections[PROJECT_SECTION] = projects
    balancing = PROJECT_SECTION in sections

    drops: list[BulletKey] = []
    cuts: dict[str, dict[int, int]] = {}
    adds: dict[str, dict[int, tuple[int, int]]] = {}
    planned = 0

    if balancing:
        assert work_share is not None
        wanted = _split_need(sections, need, work_share, max_rows_per_entry)
    else:
        wanted = {WORK_SECTION: need}

    for section, lines in wanted.items():
        if lines < 0:
            order = trim_order(data, scores)
            if balancing:
                order = [key for key in order if key[0] == section]
            sections[section], section_drops, cuts[section], left, shortfall = (
                _drop_and_cut(data, layout, scores, line_units, -lines, order, section)
            )
            drops.extend(section_drops)
            if shortfall > 0:
                logger.info(
                    "Content budget: %d lines cannot be cut even after dropping "
                    "%d bullets",
                    shortfall,
                    len(section_drops),
                )
            # The lines the dropped bullets free count toward the plan's coverage.
            planned -= (-lines - left) + sum(cuts[section].values())
        elif lines > 0:
            adds[section], shortfall = _allocate_add(
                sections[section],
                lines,
                balancing=balancing,
                max_rows=max_rows_per_entry,
            )
            planned += lines - shortfall

    entries: list[EntryBudget] = []
    for section, works in sections.items():
        is_work = section == WORK_SECTION
        cut = cuts.get(section, {})
        added = adds.get(section, {})
        for work in works:
            rows = len(work.rows)
            lines = work.total_lines
            dropped_rows = tuple(
                sorted(j for s, i, j in drops if s == section and i == work.index)
            )
            common: dict[str, Any] = {
                "text_format": text_format,
                "dropped": dropped_rows,
                "business_layout": business_layout and is_work,
            }
            if cut.get(work.index, 0) > 0:
                taken = cut[work.index]
                shorten = sum(max(0, n - 1) for n in work.lines)
                removed = max(0, taken - shorten)
                entries.append(
                    _entry_budget(
                        work,
                        mode="condense",
                        target_rows=rows - removed,
                        target_lines=lines - taken,
                        **common,
                    )
                )
            elif added.get(work.index, (0, 0))[1] > 0:
                new_rows, new_lines = added[work.index]
                entries.append(
                    _entry_budget(
                        work,
                        mode="expand",
                        target_rows=rows + new_rows,
                        target_lines=lines + new_lines,
                        **common,
                    )
                )
            elif is_work and business_layout and rows >= 1 and not _work_laid_out(work):
                entries.append(
                    _entry_budget(
                        work,
                        mode="restructure",
                        target_rows=rows,
                        target_lines=lines,
                        **common,
                    )
                )
            elif (
                is_work
                and not business_layout
                and text_format
                and work.result_count == 0
                and rows >= 1
            ):
                wanted_results = max(1, round(rows * RESULT_ROW_SHARE))
                entries.append(
                    _entry_budget(
                        work,
                        mode="restructure",
                        target_rows=rows + wanted_results,
                        target_lines=lines,
                        result_rows=wanted_results,
                        **common,
                    )
                )
            else:
                entries.append(
                    _entry_budget(
                        work,
                        mode="keep",
                        target_rows=rows,
                        target_lines=lines,
                        **common,
                    )
                )

    return ContentBudget(
        target_pages=target_pages,
        status=status,
        pages=layout.pages,
        last_page_fill=layout.last_page_fill,
        text_format=text_format,
        delta_lines=need,
        planned_lines=planned,
        lines_per_page=lines_per_page,
        reliable=reliable,
        entries=tuple(entries),
        drops=tuple(drops),
        line_units=line_units,
        business_layout=business_layout,
        work_share=work_share if balancing else None,
    )


def budget_suggestions(budget: ContentBudget) -> list[str]:
    """Short plain-text next steps for an agent that writes the draft itself."""
    notes: list[str] = []
    if budget.status == "unlimited":
        notes.append("No page target: keep each entry at its current length.")
    elif budget.status == "fit":
        notes.append("The resume already fills the target. Keep its length.")
    elif budget.status == "over":
        notes.append(
            f"Over the target: remove about {-budget.delta_lines} lines. Cut Skills the "
            "job does not ask for first, then Awards, then Certifications, then "
            "condense work entries."
        )
    else:
        notes.append(
            f"Under the target: add about {budget.delta_lines} lines to work "
            "entries, using only facts and methods the master entry supports."
        )
    if budget.drops:
        notes.append(
            "Drop these least relevant bullets first: "
            + ", ".join(bullet_path(*key) for key in budget.drops)
            + "."
        )
    if budget.shortfall_lines:
        notes.append(
            f"Entry limits leave about {abs(budget.shortfall_lines)} lines uncovered."
        )
    if not budget.reliable:
        notes.append("Line counts are estimates: the layout probe did not answer.")
    return notes


def _mode_line(
    entry: EntryBudget, text_format: bool, business_layout: bool = False
) -> str:
    unit = entry.unit
    rows_word = "paragraphs" if business_layout else "rows"
    parts = [
        f"{entry.path} | {entry.label} | {entry.mode.upper()}",
        f"now {entry.current_rows} rows, {entry.current_lines} lines",
    ]
    if entry.mode != "keep":
        parts.append(
            f"target {entry.target_rows} {rows_word} ({entry.min_rows} to "
            f"{entry.max_rows}), about {entry.target_lines} lines"
        )
    if business_layout:
        parts.append(f"paragraph at most {entry.action_max_units} {unit}")
    else:
        parts.append(
            f"action row at most {entry.action_max_units} {unit}"
            + (
                f", result row at most {entry.result_max_units} {unit}"
                if text_format
                else ""
            )
        )
    if text_format and not business_layout and entry.result_rows:
        parts.append(f"{entry.result_rows} result row(s)")
    if entry.dropped_rows:
        parts.append("least relevant rows already removed")
    return " | ".join(parts)


def render_budget_block(
    budget: ContentBudget, *, create_mode: bool = False, agent_mode: bool = False
) -> str:
    """The budget as prompt text. Empty when there is nothing to say (no page target
    and nothing to restructure).

    ``agent_mode`` words the "How to apply it" line for a calling agent that writes the
    whole resume data itself (the MCP ``plan_content_budget`` tool), not diffs."""
    active = [e for e in budget.entries if e.mode != "keep"]
    if budget.status == "unlimited" and not active:
        return ""
    lines: list[str] = ["CONTENT BUDGET (measured on this resume's real layout):"]
    work_entries = [e for e in budget.entries if e.section == WORK_SECTION]
    project_entries = [
        e for e in budget.entries if e.section == PROJECT_SECTION and e.mode != "keep"
    ]
    balancing = budget.work_share is not None
    if budget.target_pages is not None:
        state = (
            f"Page target: {format_pages(budget.target_pages)} page(s). "
            f"Now: {budget.pages} page(s), "
            f"last page {round(budget.last_page_fill * 100)}% full."
        )
        if budget.status == "over":
            state += f" Remove about {-budget.delta_lines} lines in total."
        elif budget.status == "under":
            state += f" Add about {budget.delta_lines} lines in total."
        else:
            state += (
                " Length is on target (a last page between "
                f"{fill_window_text(budget.target_pages)} full counts): "
                + (
                    "keep the total length and follow the targets below."
                    if balancing
                    else "keep each entry's length."
                )
            )
        lines.append(state)
    else:
        lines.append(
            "No page target: keep the total length and follow the targets below."
            if balancing
            else "No page target: keep each entry's current length."
        )
    if budget.work_share is not None:
        lines.append(
            "Section balance asked by the user: work experience "
            f"{budget.work_share}%, projects {100 - budget.work_share}% of the "
            "description lines. The entry targets below already apply it."
        )
    if not budget.reliable:
        lines.append("(Line counts are estimates.)")
    lines.append(
        "Measure rows in characters for Chinese, Japanese and Korean text and in "
        "words for every other language. One line holds about "
        f"{budget.line_units.get(False, DEFAULT_LINE_UNITS[False])} words or "
        f"{budget.line_units.get(True, DEFAULT_LINE_UNITS[True])} characters. "
        + (
            f"A paragraph (one row) may take at most {PARAGRAPH_MAX_LINES} lines."
            if budget.business_layout
            else f"An action row may take at most {ACTION_MAX_LINES} lines. "
            + (
                'A result row ("-> ...") takes at most '
                f"{RESULT_MAX_LINES} line and holds only the outcome of the action row "
                "above it."
                if budget.text_format
                else ""
            )
        )
    )
    # Result rows ("-> ...") only exist in the text format and never with paragraphs.
    result_rows = budget.text_format and not budget.business_layout
    together = (
        "" if budget.business_layout else "; action rows and result rows count together"
    )
    lines.append("Work entries:")
    for entry in work_entries:
        lines.append(
            "- " + _mode_line(entry, budget.text_format, budget.business_layout)
        )
    if project_entries:
        lines.append("Project entries:")
        for entry in project_entries:
            lines.append("- " + _mode_line(entry, budget.text_format))
    if agent_mode:
        lines.append(
            "How to apply it: in resume_data, write every work entry's "
            '"description" list with the row count the work history above gives '
            f"for it (plus or minus one{together}), and keep descriptionStyles the "
            "same length as description"
            + (
                ', with "result" for a result row (or start the row with "-> ").'
                if result_rows
                else "."
            )
            + " Leave KEEP entries as they are."
        )
    elif create_mode:
        lines.append(
            'How to apply it: write every work entry\'s "description" list with the '
            "row count the work history above gives for it (plus or minus one"
            f"{together})"
            + (', a result row starting with "-> ".' if result_rows else ".")
            + (
                " Do the same for every project listed under Project entries."
                if project_entries
                else ""
            )
        )
    else:
        lines.append(
            "How to apply it: for every entry that is not KEEP, send ONE change with "
            'action "rewrite_rows" on that entry\'s description path. Its value is the '
            "complete list of rows for the entry, in order"
            + (', result rows starting with "-> ".' if result_rows else ".")
            + " Leave KEEP entries and every other field alone."
        )
    modes = {e.mode for e in active}
    if "condense" in modes:
        lines.append(
            "CONDENSE: tighten wording and merge or remove the least relevant rows. "
            "Keep every number and the strongest, most job-relevant rows; keep at "
            "least one row."
        )
    if "expand" in modes:
        if create_mode:
            lines.append(
                "EXPAND: add rows under the entry's existing company. Plausible "
                "numbers are allowed. Never copy names, companies or numbers from the "
                "style sample. Company, location and years never change."
            )
        else:
            lines.append(
                "EXPAND: add rows describing responsibilities and methods that fit "
                "this entry, combining the job description with what the entry "
                "already says. You may use tools and skills named in the job "
                "description. Use only numbers that already appear in this entry. "
                "Company, title, location and dates never change. Do not add the "
                "tools you mention to Skills."
            )
    if budget.business_layout:
        lines.extend(business_layout_rules(create_mode=create_mode))
        if project_entries:
            lines.append(
                "The business layout applies to work entries only: project entries "
                "keep one row per point."
            )
    elif "restructure" in modes or (budget.text_format and (active or create_mode)):
        lines.append(
            "RESTRUCTURE: where a row holds an action and its outcome, split it into "
            'an action row and a result row that starts with "-> ". Do not repeat the '
            "action in the result row."
        )
    lines.append("Never use em dashes.")
    return "\n".join(lines)


def business_layout_rules(*, create_mode: bool) -> list[str]:
    """The prompt rules for business paragraphs (English: the model reads them, the
    resume itself is written in the output language).

    The result marker is `` -> `` on purpose: a model cannot be trusted to type two
    full-width spaces, so ``business_layout.layout_rows`` turns the marker into the
    real separator after the answer comes back.
    """
    rules = [
        "BUSINESS LAYOUT: write each work entry as short paragraphs, one paragraph per "
        "business or project. One paragraph is one row of the entry's description "
        f"list and takes 2 to {PARAGRAPH_MAX_LINES} lines. Do not write a summary "
        'paragraph or a heading row, and do not start a row with "- " or "-> ". '
        "This layout replaces every earlier instruction about action rows and result "
        'rows (including a result row that starts with "-> ").',
        "Say what was done first. Only when that work has a result that can be "
        'measured, end the same paragraph with " -> " followed by the result (type '
        "the marker exactly; it is turned into a full stop and a wide gap after you "
        "answer). Work that cannot be measured has no result part: do not force one.",
        "Never write a source or evidence row, a source in parentheses, or a separate "
        'row that starts with "->". The result stays in the same paragraph.',
    ]
    if create_mode:
        rules.append(
            "Businesses, numbers and results may be invented, but give a result part "
            "only to work that can be measured. Never copy names, companies or numbers "
            "from the style sample."
        )
    else:
        rules.append(
            "Use only businesses, tools and numbers this entry already contains. When "
            "the entry states no result for a piece of work, write no result part for "
            "it: never add one."
        )
    return rules


def render_style_caps(budget: ContentBudget) -> str:
    """Per-row length caps for the writing loop's style rule. The loop only rewrites
    existing rows, so only the caps matter, not the row counts."""
    words = budget.line_units.get(False, DEFAULT_LINE_UNITS[False])
    chars = budget.line_units.get(True, DEFAULT_LINE_UNITS[True])
    if budget.business_layout:
        return (
            f"Length caps: one line holds about {words} words or {chars} characters. "
            f"A paragraph stays within {PARAGRAPH_MAX_LINES * words} words "
            f"({PARAGRAPH_MAX_LINES * chars} characters for Chinese, Japanese or "
            "Korean)."
        )
    text = (
        f"Length caps: one line holds about {words} words or {chars} characters. "
        f"An action row stays within {ACTION_MAX_LINES * words} words "
        f"({ACTION_MAX_LINES * chars} characters for Chinese, Japanese or Korean)."
    )
    if budget.text_format:
        text += (
            f" A result row stays within {RESULT_MAX_LINES * words} words "
            f"({RESULT_MAX_LINES * chars} characters)."
        )
    return text
