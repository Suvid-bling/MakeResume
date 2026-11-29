"""``plan_length`` with the business-paragraph switch."""

from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.schemas.models import ImproveDiffResult, PageFitSettings, ResumeChange
from app.services import length_flow
from app.services.bullet_selector import PageMeasureError
from app.services.page_fit import LayoutMeasurement

DATA: dict[str, Any] = {
    "workExperience": [
        {
            "title": "Engineer",
            "company": "Acme",
            "years": "2020 - 2024",
            "description": [f"Built service {i} for billing" for i in range(5)],
            "descriptionStyles": ["bullet"] * 5,
        }
    ],
    "additional": {"technicalSkills": ["Python"]},
}


async def _plan(**kwargs: Any) -> length_flow.LengthPlan:
    return await length_flow.plan_length(
        DATA,
        job_keywords={},
        job_description="",
        description_format=kwargs.pop("description_format", "bullet"),
        **kwargs,
    )


async def test_without_the_switch_no_page_target_means_no_budget() -> None:
    plan = await _plan(page_fit=None, target_pages=None)
    assert plan.budget is None
    assert plan.block == ""


async def test_the_switch_plans_a_budget_without_a_page_target() -> None:
    plan = await _plan(page_fit=None, target_pages=None, business_layout=True)
    assert plan.business_layout is True
    assert plan.budget is not None and plan.budget.business_layout
    assert plan.budget.status == "unlimited"
    assert "BUSINESS LAYOUT" in plan.block


async def test_the_switch_still_plans_when_the_page_cannot_be_measured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        length_flow,
        "measure_layout_within_budget",
        AsyncMock(side_effect=PageMeasureError("no renderer")),
    )
    off = await _plan(page_fit=PageFitSettings(), target_pages=1)
    on = await _plan(page_fit=PageFitSettings(), target_pages=1, business_layout=True)
    assert off.budget is None  # the old behaviour: no budget, nothing in the prompt
    assert on.budget is not None
    assert on.budget.status == "unlimited"  # lengths stay, only the rules apply
    assert "BUSINESS LAYOUT" in on.block


async def test_the_switch_reaches_the_measured_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        length_flow,
        "measure_layout_within_budget",
        AsyncMock(return_value=LayoutMeasurement(pages=1, last_page_fill=0.95)),
    )
    plan = await _plan(page_fit=PageFitSettings(), target_pages=1, business_layout=True)
    assert plan.budget is not None and plan.budget.business_layout
    entry = plan.budget.entry("workExperience[0].description")
    assert entry is not None and entry.mode == "restructure"
    assert entry.result_rows == 0


_FIT_PATH = "workExperience[0].description"
_FIT_ROWS = [f"负责业务{chr(65 + i)}的开发和维护" for i in range(6)]


def _fit_data() -> dict[str, Any]:
    return {
        "workExperience": [
            {
                "title": "工程师",
                "company": "云岚科技",
                "years": "2021 - 2024",
                "description": list(_FIT_ROWS),
                "descriptionStyles": ["bullet"] * 6,
            }
        ],
        "additional": {"technicalSkills": []},
    }


def _measure_by_layout(candidate: dict[str, Any], _page_fit: Any) -> LayoutMeasurement:
    """Over the page while the entry still has bullets, on target once it is plain."""
    styles = candidate["workExperience"][0].get("descriptionStyles") or []
    done = bool(styles) and all(style == "plain" for style in styles)
    return LayoutMeasurement(
        pages=1 if done else 2, last_page_fill=0.95 if done else 0.5
    )


async def _length_fit(
    monkeypatch: pytest.MonkeyPatch, *, business_layout: bool
) -> tuple[Any, list[dict[str, Any]]]:
    monkeypatch.setattr(
        length_flow,
        "measure_layout_within_budget",
        AsyncMock(side_effect=_measure_by_layout),
    )
    calls: list[dict[str, Any]] = []

    async def generate_diffs(**kwargs: Any) -> ImproveDiffResult:
        calls.append(kwargs)
        return ImproveDiffResult(
            changes=[
                ResumeChange(
                    path=_FIT_PATH,
                    action="rewrite_rows",
                    original=None,
                    value=["负责手机自动化的开发 -> 减少了人工操作"],
                    reason="fit",
                )
            ]
        )

    data = _fit_data()
    plan = length_flow.LengthPlan(1, "bullet", data, business_layout=business_layout)
    outcome = await length_flow.run_tailor_length_fit(
        data,
        source=data,
        plan=plan,
        page_fit=PageFitSettings(),
        job_description="",
        job_keywords={},
        language="zh",
        master=data,
        generate_diffs=generate_diffs,
    )
    return outcome, calls


async def test_a_length_fit_round_asks_for_paragraphs_and_accepts_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, calls = await _length_fit(monkeypatch, business_layout=True)

    assert len(calls) == 1  # one round, one call
    assert "BUSINESS LAYOUT" in calls[0]["length_budget"]
    entry = outcome.data["workExperience"][0]
    assert entry["description"] == ["负责手机自动化的开发。\u3000\u3000减少了人工操作"]
    assert entry["descriptionStyles"] == ["plain"]
    assert outcome.summary.status == "fit"
    # The source the preview registers carries the same paragraphs.
    assert outcome.source["workExperience"][0]["description"] == entry["description"]


async def test_a_length_fit_round_without_the_switch_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, calls = await _length_fit(monkeypatch, business_layout=False)

    # This fake page only counts paragraphs as "fit", so every round runs (the real
    # limit is three); none of them carries the paragraph rules.
    assert 1 <= len(calls) <= 3
    assert all("BUSINESS LAYOUT" not in call["length_budget"] for call in calls)
    assert "plain" not in outcome.data["workExperience"][0]["descriptionStyles"]
