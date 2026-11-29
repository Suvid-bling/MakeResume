"""The writing pass with the business-paragraph switch makes no AI call."""

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.services.writing_loop import (
    finalized_writing_report,
    run_writing_loop,
    scrub_resume_em_dashes,
)
from app.services.writing_quality import check_writing

FW = "\u3000"
WEAK = "Responsible for migrating 12 services to Kubernetes"
DASHED = "Built the search page — fast and simple"


def _resume() -> dict[str, Any]:
    return {
        "summary": "Platform engineer — Kubernetes focus.",
        "workExperience": [
            {
                "title": "Engineer",
                "company": "Acme",
                "years": "2020 - 2023",
                "description": [f"{WEAK}.{FW}{FW}Cut deploy time 40%.", DASHED],
                "descriptionStyles": ["plain", "plain"],
            }
        ],
        "personalProjects": [
            {
                "name": "Side",
                "description": ["Wrote a parser — with tests"],
                "descriptionStyles": ["bullet"],
            }
        ],
        "additional": {"technicalSkills": ["Kubernetes"]},
    }


@pytest.mark.asyncio
async def test_no_ai_call_and_em_dashes_are_scrubbed_by_code() -> None:
    llm = AsyncMock(side_effect=AssertionError("the AI must not be called"))
    with (
        patch("app.services.writing_loop.complete_json", llm),
        patch("app.services.writing_loop.rewrite_writing", llm),
        patch("app.services.writing_loop.critique_writing", llm),
    ):
        result = await run_writing_loop(
            _resume(), language="en", rewrite=True, heavy=True, business_layout=True
        )

    assert llm.await_count == 0
    assert result.data["summary"] == "Platform engineer, Kubernetes focus."
    assert result.data["personalProjects"][0]["description"] == [
        "Wrote a parser, with tests"
    ]
    assert result.data["workExperience"][0]["description"][1] == (
        "Built the search page, fast and simple"
    )
    # The full-width separator of an untouched paragraph is left alone.
    assert result.data["workExperience"][0]["description"][0] == (
        f"{WEAK}.{FW}{FW}Cut deploy time 40%."
    )
    assert result.report.rewritten_paths == []
    assert result.report.critic_notes == []
    assert not any(f.severity == "hard" for f in result.report.findings)


@pytest.mark.asyncio
async def test_the_input_is_not_mutated() -> None:
    data = _resume()
    await run_writing_loop(data, language="en", business_layout=True)
    assert data["summary"] == "Platform engineer — Kubernetes focus."


@pytest.mark.asyncio
async def test_without_the_switch_the_loop_still_calls_the_critic() -> None:
    llm = AsyncMock(side_effect=[{"bullets": []}, {"changes": []}])
    with patch("app.services.writing_loop.complete_json", llm):
        await run_writing_loop(_resume(), language="en")
    assert llm.await_count >= 1


def test_scrub_only_touches_rows_with_an_em_dash() -> None:
    data = {
        "summary": "Two  spaces stay.",
        "workExperience": [{"description": ["a  b", "c — d"]}],
    }
    result = scrub_resume_em_dashes(data)
    assert result["summary"] == "Two  spaces stay."
    assert result["workExperience"][0]["description"] == ["a  b", "c, d"]


def test_business_mode_skips_the_opener_length_and_metric_rules() -> None:
    data = {
        "workExperience": [],
        "personalProjects": [
            {
                "description": ["Responsible for the parser " + "word " * 40],
                "descriptionStyles": ["bullet"],
            }
        ],
    }
    off = {f.rule for f in check_writing(data, "en")}
    on = {f.rule for f in check_writing(data, "en", business_layout=True)}
    assert {"weak_opener", "long_bullet", "no_metric"} <= off
    assert not on & {"weak_opener", "long_bullet", "no_metric"}


def test_em_dash_stays_a_hard_finding_in_business_mode() -> None:
    data = {"summary": "Fast — and simple"}
    findings = check_writing(data, "zh", business_layout=True)
    assert [(f.rule, f.severity) for f in findings] == [("em_dash", "hard")]


def test_finalized_report_uses_the_same_rules_for_data_and_baseline() -> None:
    data = {
        "workExperience": [],
        "personalProjects": [
            {"description": ["Responsible for X"], "descriptionStyles": ["bullet"]}
        ],
    }
    on = finalized_writing_report(None, data, "en", data, business_layout=True)
    off = finalized_writing_report(None, data, "en", data)
    assert on.findings == [] or all(f.rule != "weak_opener" for f in on.findings)
    assert any(f.rule == "weak_opener" for f in off.findings)
    assert on.before_score is not None and on.before_score >= off.before_score  # type: ignore[operator]
