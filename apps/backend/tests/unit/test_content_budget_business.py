"""Content budget in business-paragraph mode, and untouched without it."""

from typing import Any

import pytest

from app.services.content_budget import (
    PARAGRAPH_MAX_LINES,
    paragraph_count,
    plan_budget,
    render_budget_block,
    render_style_caps,
)
from app.services.page_fit import LayoutMeasurement

PATH = "workExperience[0].description"
FW = "\u3000"


def _data(
    rows: int = 6, *, styles: list[str] | None = None, text: str | None = None
) -> dict[str, Any]:
    description = [
        text if text is not None else f"Built service {i} that cut latency for billing"
        for i in range(rows)
    ]
    return {
        "workExperience": [
            {
                "id": 1,
                "title": "Engineer",
                "company": "Acme",
                "years": "2020 - 2024",
                "description": description,
                "descriptionStyles": styles or ["bullet"] * rows,
            }
        ],
        "additional": {"technicalSkills": ["Python"]},
    }


def _layout(pages: int, fill: float) -> LayoutMeasurement:
    return LayoutMeasurement(pages=pages, last_page_fill=fill)


@pytest.mark.parametrize(
    ("lines", "paragraphs"), [(0, 1), (1, 1), (2, 1), (4, 2), (5, 2), (10, 4), (13, 5)]
)
def test_paragraph_count_follows_two_and_a_half_lines_each(
    lines: int, paragraphs: int
) -> None:
    assert paragraph_count(lines) == paragraphs


def test_business_budget_plans_paragraphs_without_result_rows() -> None:
    budget = plan_budget(
        _data(6), _layout(1, 0.95), 1, description_format="text", business_layout=True
    )
    entry = budget.entry(PATH)
    assert entry is not None
    assert budget.business_layout is True
    assert entry.mode == "restructure"  # bullets are not paragraphs yet
    assert entry.result_rows == 0
    assert entry.result_max_units == 0
    # 6 one-line rows are 6 lines: 6 / 2.5 rounds to 2 paragraphs, plus or minus one.
    assert (entry.target_rows, entry.min_rows, entry.max_rows) == (2, 1, 3)
    assert entry.action_max_units == entry.line_units * PARAGRAPH_MAX_LINES


def test_text_format_does_not_ask_for_result_rows_in_business_mode() -> None:
    plain = plan_budget(_data(6), _layout(1, 0.95), 1, description_format="text")
    business = plan_budget(
        _data(6), _layout(1, 0.95), 1, description_format="text", business_layout=True
    )
    assert plain.entry(PATH).result_rows > 0  # type: ignore[union-attr]
    assert business.entry(PATH).result_rows == 0  # type: ignore[union-attr]
    for create_mode in (False, True):
        block = render_budget_block(business, create_mode=create_mode)
        # None of the instructions that ask for result rows.
        assert 'starting with "-> "' not in block
        assert 'A result row ("-> ...")' not in block
        assert "RESTRUCTURE:" not in block
        assert "action rows and result rows count together" not in block
        assert "result row(s)" not in block
    assert 'A result row ("-> ...")' in render_budget_block(plain)


def test_an_entry_already_in_paragraphs_is_kept() -> None:
    data = _data(2, styles=["plain", "plain"], text=f"做了 A。{FW}{FW}成效 B。")
    budget = plan_budget(data, _layout(1, 0.95), 1, business_layout=True)
    assert budget.entry(PATH).mode == "keep"  # type: ignore[union-attr]
    # Nothing to change and no page target: no text for the prompt.
    unlimited = plan_budget(data, _layout(1, 0.95), None, business_layout=True)
    assert render_budget_block(unlimited) == ""


def test_expand_and_condense_targets_are_paragraph_counts() -> None:
    under = plan_budget(_data(10), _layout(1, 0.4), 1, business_layout=True)
    # A small overage (about 2 lines) that one entry can absorb without dropping rows.
    over = plan_budget(
        _data(10), _layout(2, 0.5), 1, business_layout=True, adjust_lines=-25
    )
    grown = under.entry(PATH)
    cut = over.entry(PATH)
    assert grown is not None and cut is not None
    assert grown.mode == "expand" and cut.mode == "condense"
    assert grown.target_rows == paragraph_count(grown.target_lines)
    assert cut.target_rows == paragraph_count(cut.target_lines)
    assert grown.target_rows > cut.target_rows


def test_tailor_and_create_blocks_carry_their_own_rules() -> None:
    budget = plan_budget(_data(6), _layout(1, 0.95), 1, business_layout=True)
    tailor = render_budget_block(budget)
    create = render_budget_block(budget, create_mode=True)
    for block in (tailor, create):
        assert "BUSINESS LAYOUT" in block
        assert '" -> "' in block  # the marker the code turns into the separator
        assert "do not force one" in block
        assert "Never write a source or evidence row" in block
        assert "A paragraph (one row) may take at most 3 lines." in block
        assert "paragraphs" in block
        assert "Never use em dashes." in block
    assert (
        "Use only businesses, tools and numbers this entry already contains" in tailor
    )
    assert "never add one" in tailor
    assert "may be invented" not in tailor
    assert "may be invented" in create
    assert "Never copy names, companies or numbers" in create


def test_business_style_caps_use_the_paragraph_limit() -> None:
    budget = plan_budget(_data(6), _layout(1, 0.95), 1, business_layout=True)
    caps = render_style_caps(budget)
    assert "A paragraph stays within" in caps
    assert "result row" not in caps
    assert "result row" in render_style_caps(
        plan_budget(_data(6), _layout(1, 0.95), 1, description_format="text")
    )


def test_to_dict_reports_the_mode_only_when_on() -> None:
    off = plan_budget(_data(6), _layout(1, 0.95), 1)
    on = plan_budget(_data(6), _layout(1, 0.95), 1, business_layout=True)
    assert "business_layout" not in off.to_dict()
    assert on.to_dict()["business_layout"] is True


@pytest.mark.parametrize("description_format", ["bullet", "text"])
@pytest.mark.parametrize("fill", [0.4, 0.95, 0.5])
def test_the_budget_text_is_unchanged_when_the_switch_is_off(
    description_format: str, fill: float
) -> None:
    pages = 2 if fill == 0.5 else 1
    explicit = plan_budget(
        _data(6),
        _layout(pages, fill),
        1,
        description_format=description_format,
        business_layout=False,
    )
    default = plan_budget(
        _data(6), _layout(pages, fill), 1, description_format=description_format
    )
    for create_mode in (False, True):
        block = render_budget_block(explicit, create_mode=create_mode)
        assert block == render_budget_block(default, create_mode=create_mode)
        assert "BUSINESS LAYOUT" not in block
        assert "paragraph" not in block


def test_the_off_block_keeps_its_known_wording() -> None:
    budget = plan_budget(_data(6), _layout(1, 0.4), 1, description_format="text")
    block = render_budget_block(budget)
    assert "An action row may take at most 2 lines. " in block
    assert 'A result row ("-> ...") takes at most 1 line' in block
    assert (
        "(plus or minus one; action rows and result rows count together)"
        in render_budget_block(budget, create_mode=True)
    )
    assert "RESTRUCTURE: where a row holds an action and its outcome" in block
