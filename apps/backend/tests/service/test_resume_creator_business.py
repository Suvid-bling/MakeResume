"""Create mode with the business-paragraph switch (LLM mocked)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.prompts.style import get_style_sample
from app.services.content_budget import plan_budget
from app.services.page_fit import LayoutMeasurement
from app.services.resume_creator import (
    check_created_style,
    generate_created_content,
    merge_created_content,
    render_create_budget,
    render_style_rules,
    repair_created_length,
)
from app.services.style_profile import compute_style_profile

FW = "\u3000"
NUDGE_EVERY_ROW = "Nearly every bullet should state a quantified result"


def _master() -> dict[str, Any]:
    return {
        "personalInfo": {"name": "林子墨", "title": "工程师"},
        "summary": "旧简介。",
        "workExperience": [
            {
                "id": 1,
                "title": "工程师",
                "company": "云岚科技",
                "location": "上海",
                "years": "2021 - 2024",
                "description": ["旧的一行"],
                "descriptionStyles": ["bullet"],
            }
        ],
        "education": [],
        "personalProjects": [],
        "additional": {"technicalSkills": ["Python"]},
        "customSections": {},
        "sectionMeta": [],
    }


def _draft(
    rows: list[str], summary: str = "后端工程师。擅长调度系统。"
) -> dict[str, Any]:
    return {
        "title": "后端工程师",
        "summary": summary,
        "workExperience": [{"index": 0, "title": "后端工程师", "description": rows}],
        "technicalSkills": ["Go", "Redis"],
    }


def _budget() -> Any:
    return plan_budget(
        _master(),
        LayoutMeasurement(pages=0, last_page_fill=0.0),
        None,
        business_layout=True,
    )


def _profile(sample_id: str) -> tuple[Any, Any]:
    sample = get_style_sample(sample_id)
    assert sample is not None
    return sample, compute_style_profile(sample)


async def _generate(
    sample_id: str, *, business_layout: bool, calls: AsyncMock
) -> tuple[dict[str, Any], list[Any]]:
    sample, profile = _profile(sample_id)
    extra: dict[str, Any] = {}
    if business_layout:
        extra = {"budget": _budget(), "business_layout": True}
    with patch("app.services.resume_creator.complete_json", calls):
        return await generate_created_content(
            master_data=_master(),
            job_description="后端工程师，负责任务调度系统。",
            job_keywords={"required_skills": ["Go"]},
            sample_text=sample.text,
            profile=profile,
            language="zh",
            max_bullets_per_entry=None,
            **extra,
        )


async def test_the_first_prompt_carries_the_paragraph_rules_and_no_number_in_every_row() -> (
    None
):
    on = AsyncMock(return_value=_draft(["做了 A。"]))
    await _generate("senior_fullstack_zh", business_layout=True, calls=on)
    prompt = on.call_args.kwargs["prompt"]
    assert "BUSINESS LAYOUT" in prompt
    assert "may be invented" in prompt  # the Create version of the rules
    assert NUDGE_EVERY_ROW not in prompt

    # The old sample asks for a number in every row; off, nothing changes.
    off = AsyncMock(return_value=_draft(["做了 A。"] * 4))
    await _generate("senior_fullstack_zh", business_layout=False, calls=off)
    off_prompt = off.call_args.kwargs["prompt"]
    assert NUDGE_EVERY_ROW in off_prompt
    assert "BUSINESS LAYOUT" not in off_prompt


async def test_the_business_sample_runs_with_the_switch() -> None:
    calls = AsyncMock(return_value=_draft(["做了 A。"]))
    await _generate("backend_agent_business_zh", business_layout=True, calls=calls)
    prompt = calls.call_args.kwargs["prompt"]
    assert "BUSINESS LAYOUT" in prompt
    assert "林子墨" in prompt  # the sample is shown as the style reference
    assert f"。{FW}{FW}" in prompt


async def test_stray_result_and_source_rows_cost_no_repair_call() -> None:
    rows = ["做了 A，用 Redis -> 成效提升 20%", "-> 出处：压测报告", "做了 B"]
    calls = AsyncMock(return_value=_draft(rows))
    _result, checks = await _generate(
        "backend_agent_business_zh", business_layout=True, calls=calls
    )
    assert calls.await_count == 1
    assert not any(c.code == "bullet_count_mismatch" for c in checks)
    assert not any(c.code in ("low_quantification", "length_drift") for c in checks)


async def test_the_repair_prompt_carries_the_paragraph_rules() -> None:
    dirty = _draft(
        ["做了 A"], summary="曾在澄光数据工作。"
    )  # a sample company, not in the master
    clean = _draft(["做了 A"])
    calls = AsyncMock(side_effect=[dirty, clean])
    _result, checks = await _generate(
        "backend_agent_business_zh", business_layout=True, calls=calls
    )
    assert calls.await_count == 2
    repair_prompt = calls.await_args_list[1].kwargs["prompt"]
    assert "Problems to fix" in repair_prompt
    assert "BUSINESS LAYOUT" in repair_prompt
    assert any(c.code == "repair_applied" for c in checks)


def test_row_count_counts_paragraphs_only_with_the_switch() -> None:
    _sample, profile = _profile("backend_agent_business_zh")
    content = _draft(["做了 A -> 成效 B", "-> 出处：报告", "做了 C"])
    kwargs: dict[str, Any] = {
        "jd_text": "",
        "master_text": "",
        "same_language": True,
        "from_budget": True,
    }
    hard_on, _ = check_created_style(
        content, profile, [2], business_layout=True, **kwargs
    )
    hard_off, _ = check_created_style(content, profile, [1], **kwargs)
    assert not any(c.code == "bullet_count_mismatch" for c in hard_on)
    assert any(c.code == "bullet_count_mismatch" for c in hard_off)  # 3 rows, target 1


def test_quantification_and_length_notes_are_skipped_with_the_switch() -> None:
    _sample, profile = _profile("senior_fullstack_zh")  # every row has a number
    content = _draft(["做了一件没有数字的事", "又做了一件事"])
    kwargs: dict[str, Any] = {
        "jd_text": "",
        "master_text": "",
        "same_language": True,
    }
    _, soft_on = check_created_style(
        content, profile, [2], business_layout=True, **kwargs
    )
    _, soft_off = check_created_style(content, profile, [2], **kwargs)
    assert "low_quantification" in {c.code for c in soft_off}
    assert not {c.code for c in soft_on} & {"low_quantification", "length_drift"}


def test_style_rules_drop_the_number_in_every_row_rule_only_with_the_switch() -> None:
    _sample, profile = _profile("senior_fullstack_zh")
    off = render_style_rules(profile, [4], same_language=True, budgeted=True)
    on = render_style_rules(
        profile, [4], same_language=True, budgeted=True, business_layout=True
    )
    assert NUDGE_EVERY_ROW in off
    assert NUDGE_EVERY_ROW not in on
    assert "end with its result" in on
    assert "Keep each bullet roughly" not in on and "Keep each bullet roughly" in off


def test_merge_lays_the_rows_out_as_plain_paragraphs() -> None:
    content = _draft(["- 做了 A，用 Redis -> 成效提升 20%", "-> 出处：报告", "做了 B"])
    merged = merge_created_content(
        _master(),
        content,
        role_title="后端工程师",
        max_bullets_per_entry=None,
        business_layout=True,
    )
    entry = merged["workExperience"][0]
    assert entry["description"] == [f"做了 A，用 Redis。{FW}{FW}成效提升 20%", "做了 B"]
    assert entry["descriptionStyles"] == ["plain", "plain"]
    # Company and the other master fields are still untouched.
    assert entry["company"] == "云岚科技" and entry["years"] == "2021 - 2024"


def test_merge_respects_the_per_entry_cap_in_paragraphs() -> None:
    content = _draft(["做了 A", "做了 B", "做了 C"])
    merged = merge_created_content(
        _master(),
        content,
        role_title="x",
        max_bullets_per_entry=2,
        business_layout=True,
    )
    assert merged["workExperience"][0]["description"] == ["做了 A", "做了 B"]


def test_merge_is_unchanged_without_the_switch() -> None:
    content = _draft(["做了 A -> 成效", "-> 效果 B"])
    merged = merge_created_content(
        _master(), content, role_title="x", max_bullets_per_entry=None
    )
    entry = merged["workExperience"][0]
    assert entry["description"] == ["做了 A -> 成效", "效果 B"]
    assert entry["descriptionStyles"] == ["bullet", "result"]


def test_the_budget_text_has_the_rules_even_without_a_budget() -> None:
    plain = render_create_budget(None, None)
    assert "BUSINESS LAYOUT" not in plain
    with_rules = render_create_budget(None, None, business_layout=True)
    assert "BUSINESS LAYOUT" in with_rules and "may be invented" in with_rules
    from_budget = render_create_budget(_budget(), None, business_layout=True)
    assert "BUSINESS LAYOUT" in from_budget
    assert "paragraph" in from_budget


@pytest.mark.parametrize("cap", [None, 3])
def test_the_per_entry_cap_line_still_follows_the_budget(cap: int | None) -> None:
    text = render_create_budget(_budget(), cap, business_layout=True)
    assert ("Write at most 3 bullets per entry." in text) is (cap == 3)


async def _repair(*, business_layout: bool, calls: AsyncMock) -> Any:
    sample, profile = _profile("backend_agent_business_zh")
    extra = {"business_layout": True} if business_layout else {}
    with patch("app.services.resume_creator.complete_json", calls):
        return await repair_created_length(
            data=_master(),
            layout=LayoutMeasurement(pages=2, last_page_fill=0.5),
            status="over",
            target_pages=1,
            profile=profile,
            sample_text=sample.text,
            job_description="后端工程师，负责任务调度系统。",
            job_keywords={"required_skills": ["Go"]},
            language="zh",
            max_bullets_per_entry=None,
            description_format="bullet",
            **extra,
        )


async def test_the_length_fit_repair_asks_for_paragraphs_and_lays_them_out() -> None:
    calls = AsyncMock(return_value=_draft(["做了 A，用 Redis -> 成效提升 20%"]))
    merged = await _repair(business_layout=True, calls=calls)

    prompt = calls.call_args.kwargs["prompt"]
    assert "BUSINESS LAYOUT" in prompt and "may be invented" in prompt
    assert NUDGE_EVERY_ROW not in prompt
    entry = merged["workExperience"][0]
    assert entry["description"] == [f"做了 A，用 Redis。{FW}{FW}成效提升 20%"]
    assert entry["descriptionStyles"] == ["plain"]


async def test_the_length_fit_repair_is_unchanged_without_the_switch() -> None:
    calls = AsyncMock(return_value=_draft(["做了 A -> 成效"]))
    merged = await _repair(business_layout=False, calls=calls)

    assert "BUSINESS LAYOUT" not in calls.call_args.kwargs["prompt"]
    assert merged["workExperience"][0]["descriptionStyles"] == ["bullet"]
