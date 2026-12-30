"""Business-paragraph layout for work entries (pure code, no LLM).

With the business layout (the default for Tailor and Create), every work entry is written as one short
paragraph per business: what was done, and (only when it can be measured) the result
at the end of the same paragraph, after a sentence end and two full-width spaces:

    做了什么。　　成效。

Models cannot be trusted to type full-width spaces, so the prompt asks them to put
`` -> `` in front of the result and this module turns that marker into the real
separator. It also folds stray result rows (``-> ...``) into the paragraph above,
deletes source ("出处") rows and parentheses, removes em dashes, and marks every row
``PARAGRAPH_STYLE`` (``bullet``), so each paragraph starts with a bullet marker
(``- `` in the text format). The user can still switch a row to plain in the editor.

Full-width spaces survive every later step: HTML rendering, the PDF, the page-fit row
matching (``" ".join(text.split())``), the unit counting and ``scrub_em_dashes``
(which only squeezes ASCII runs). Two ASCII spaces would not, so English text uses
``"."`` + a no-break space + a space.

Every function here is idempotent: laying out already laid-out rows changes nothing.
"""

import copy
import re
from collections.abc import Sequence
from typing import Any

from app.services.text_match import is_cjk_text
from app.services.writing_quality import scrub_em_dashes

# The row style of a business paragraph: a bullet marker at the head of each one.
PARAGRAPH_STYLE = "bullet"

FULL_WIDTH_SPACE = "\u3000"
NO_BREAK_SPACE = "\u00a0"
# What separates the action from its result, per script.
SEPARATOR_CJK = "。" + FULL_WIDTH_SPACE * 2
SEPARATOR_LATIN = "." + NO_BREAK_SPACE + " "

_ARROW = r"(?:->|→|➜)"
_ARROW_PREFIX_RE = re.compile(rf"^\s*{_ARROW}\s*")
# A row marker: "-", "*", "•" (also a run of them) or "1." / "1)". A bullet glued to
# the text ("-负责") counts when a letter follows; "-5%" is a number, not a marker.
_MARKER_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+(?:\s+|(?=[^\W\d_]))|\d+[.)]\s+)")
# "->" counts as the result marker unless it is glued to a word on its left
# ("ptr->next"); the unicode arrows count anywhere. Only the first one in a row is
# the separator.
_INLINE_ARROW_RE = re.compile(r"(?:(?<!\w)->|→|➜)")
_SOURCE_WORDS = r"(?:出处|來源|来源|数据来源|數據來源|Sources?)"
_SOURCE_ROW_RE = re.compile(rf"^\s*{_SOURCE_WORDS}\s*[:：]", re.IGNORECASE)
# A trailing "（出处：...）" / "(Source: ...)" at the end of a paragraph.
_SOURCE_TAIL_RE = re.compile(
    rf"\s*[（(]\s*{_SOURCE_WORDS}\s*[:：][^）)]*[）)]\s*[。.]?\s*$", re.IGNORECASE
)
# Punctuation that may sit at the end of the action before the separator.
_TRAILING_PUNCT_RE = re.compile(r"[\s,，;；:：、。.!！?？]+$")
_LEADING_PUNCT_RE = re.compile(r"^[\s,，;；:：、。.]+")
# An existing separator in any spelling: "。" followed by two or more blanks (ASCII or
# full-width) or by one full-width space; "." followed by two or more blanks.
_CJK_SEPARATOR_RE = re.compile(r"。(?:[ \t\u3000\u00a0]{2,}|\u3000)(?=\S)")
_LATIN_SEPARATOR_RE = re.compile(r"\.[ \t\u3000\u00a0]{2,}(?=\S)")


def _strip_marker(raw: str) -> tuple[str, bool]:
    """The row without its leading marker, and whether it was an arrow row."""
    arrow = _ARROW_PREFIX_RE.match(raw)
    if arrow:
        return raw[arrow.end() :].strip(), True
    marker = _MARKER_PREFIX_RE.match(raw)
    if marker:
        return raw[marker.end() :].strip(), False
    return raw.strip(), False


def _ends_sentence(cjk: bool) -> str:
    return "。" if cjk else "."


def join_result(action: str, result: str, *, cjk: bool) -> str:
    """``action`` + separator + ``result`` (either part may be empty)."""
    action = _TRAILING_PUNCT_RE.sub("", action.strip())
    result = _LEADING_PUNCT_RE.sub("", result.strip())
    if not action:
        return result
    if not result:
        return action + _ends_sentence(cjk)
    return action + (SEPARATOR_CJK if cjk else SEPARATOR_LATIN) + result


def _normalize_separator(text: str, *, cjk: bool) -> str:
    """Spell an existing separator the one way this module writes it."""
    text = _CJK_SEPARATOR_RE.sub(SEPARATOR_CJK, text)
    if not cjk:
        text = _LATIN_SEPARATOR_RE.sub(SEPARATOR_LATIN, text)
    return text


def _convert_inline_arrow(text: str, *, cjk: bool) -> str:
    """Turn the first inline arrow into the separator."""
    match = _INLINE_ARROW_RE.search(text)
    if match is None:
        return text
    action = text[: match.start()]
    result = text[match.end() :]
    if not action.strip():
        return result.strip()
    return join_result(action, result, cjk=cjk)


def strip_source(text: str) -> str:
    """The paragraph without a trailing source parenthesis."""
    return _SOURCE_TAIL_RE.sub("", text).strip()


def layout_rows(rows: Sequence[Any], *, cjk: bool | None = None) -> list[str]:
    """Business paragraphs from raw description rows.

    Rows may carry list markers, arrow prefixes, inline `` -> `` markers, source rows
    and em dashes. A row starting with an arrow is folded into the paragraph above
    (it becomes that paragraph's result); with nothing above it, it stands alone.
    Source rows are dropped. Empty rows are dropped.
    """
    texts = [str(row) for row in rows if isinstance(row, str)]
    if cjk is None:
        cjk = is_cjk_text(" ".join(texts))
    paragraphs: list[str] = []
    for raw_row in texts:
        for raw in re.split(r"\r?\n+", raw_row):
            text, is_arrow = _strip_marker(raw)
            if not text or _SOURCE_ROW_RE.match(text):
                continue
            # Spell an existing separator first: scrub_em_dashes squeezes two ASCII
            # spaces into one, which would erase a separator typed that way.
            text = strip_source(scrub_em_dashes(_normalize_separator(text, cjk=cjk)))
            if not text:
                continue
            text = _normalize_separator(_convert_inline_arrow(text, cjk=cjk), cjk=cjk)
            if is_arrow and paragraphs:
                paragraphs[-1] = join_result(paragraphs[-1], text, cjk=cjk)
            else:
                paragraphs.append(text)
    return paragraphs


def layout_entry(entry: dict[str, Any]) -> bool:
    """Lay out one work entry in place. False when it has nothing to lay out."""
    description = entry.get("description")
    if not isinstance(description, list) or entry.get("condensed"):
        return False
    paragraphs = layout_rows(description)
    if not paragraphs:
        return False
    entry["description"] = paragraphs
    entry["descriptionStyles"] = [PARAGRAPH_STYLE] * len(paragraphs)
    return True


def apply_business_layout(
    data: dict[str, Any], *, entries: set[int] | None = None
) -> dict[str, Any]:
    """A copy of ``data`` whose work entries are laid out as business paragraphs.

    ``entries`` limits the work to those ``workExperience`` indexes (a Tailor entry
    that was sent back keeps its original rows and styles).
    """
    result = copy.deepcopy(data)
    work = result.get("workExperience")
    if not isinstance(work, list):
        return result
    for index, entry in enumerate(work):
        if entries is not None and index not in entries:
            continue
        if isinstance(entry, dict):
            layout_entry(entry)
    return result


def is_laid_out(entry: dict[str, Any]) -> bool:
    """True when every row is a ``PARAGRAPH_STYLE`` row without an arrow or a marker.

    This checks the text only. Ordinary bullet rows pass it too, so a caller that must
    tell paragraphs from one-sentence bullets also compares the row count
    (``content_budget._work_laid_out``).
    """
    description = entry.get("description")
    styles = entry.get("descriptionStyles")
    if not isinstance(description, list) or not description:
        return False
    if not isinstance(styles, list) or len(styles) != len(description):
        return False
    return all(
        style == PARAGRAPH_STYLE
        and isinstance(row, str)
        and layout_rows([row]) == [row]
        for row, style in zip(description, styles, strict=True)
    )


def has_separator(text: str) -> bool:
    """True when a paragraph carries the action/result separator."""
    return SEPARATOR_CJK in text or SEPARATOR_LATIN in text
