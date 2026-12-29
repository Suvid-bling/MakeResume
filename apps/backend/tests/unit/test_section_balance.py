"""The work / projects balance: how the description lines are split between them."""

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.prompts.style import get_style_sample
from app.schemas.models import ImproveResumeRequest, ResumeData
from app.services.budget_acceptance import (
    REASON_NOT_BUDGETED,
    accept_rewrite_rows,
    entry_indexes,
)
from app.services.content_budget import (
    ContentBudget,
    plan_budget,
    render_budget_block,
    section_split,
)
from app.services.page_fit import LayoutMeasurement
from app.services.resume_creator import (
    generate_created_content,
    merge_created_content,
    repair_created_length,
)
from app.services.resume_wizard import bullet_targets
from app.services.style_profile import compute_style_profile

WORK = "workExperience[0].description"
PROJECT = "personalProjects[0].description"
# The content language of the style sample used below.
PROFILE = compute_style_profile(get_style_sample("senior_fullstack_zh"))  # type: ignore[arg-type]


def _rows(prefix: str, count: int) -> list[str]:
    return [f"{prefix} {i} for the billing platform team" for i in range(count)]


def _data(work: int = 6, project: int = 4) -> dict[str, Any]:
    """Every row is short, so it takes exactly one estimated line."""
    return ResumeData.model_validate(
        {
            "personalInfo": {"name": "Jane Doe", "title": "Engineer"},
            "workExperience": [
                {
                    "id": 1,
                    "title": "Engineer",
                    "company": "Acme",
                    "years": "2020 - 2024",
                    "description": _rows("Built service", work),
                }
            ],
            "personalProjects": (
                [
                    {
                        "id": 1,
                        "name": "Tracker",
                        "role": "Author",
                        "years": "2023",
                        "description": _rows("Wrote module", project),
                    }
                ]
                if project
                else []
            ),
        }
    ).model_dump()


def _plan(
    data: dict[str, Any],
    share: int | None,
    pages: int = 0,
    fill: float = 0.0,
    **kw: Any,
) -> ContentBudget:
    target = 1 if pages else None
    return plan_budget(
        data,
        LayoutMeasurement(pages=pages, last_page_fill=fill),
        target,
        work_share=share,
        **kw,
    )


def _target_lines(budget: ContentBudget) -> tuple[int, int]:
    work, project = budget.entry(WORK), budget.entry(PROJECT)
    assert work is not None and project is not None
    return work.target_lines, project.target_lines


@pytest.mark.parametrize(
    ("share", "expected"), [(40, (4, 6)), (60, (6, 4)), (70, (7, 3))]
)
def test_the_share_splits_the_existing_lines(
    share: int, expected: tuple[int, int]
) -> None:
    budget = _plan(_data(), share)
    assert budget.work_share == share
    assert _target_lines(budget) == expected


def test_without_a_share_projects_are_not_planned() -> None:
    budget = _plan(_data(), None)

    assert budget.work_share is None
    assert [e.path for e in budget.entries] == [WORK]
    assert "Project entries" not in render_budget_block(budget)


def test_without_projects_the_share_changes_nothing() -> None:
    data = _data(project=0)

    assert _plan(data, 30, 1, 0.4) == _plan(data, None, 1, 0.4)


def test_a_page_that_already_fits_is_rebalanced_at_the_same_length() -> None:
    budget = _plan(_data(), 40, 1, 0.95)

    assert budget.status == "fit"
    assert sum(_target_lines(budget)) == 10
    assert budget.budgeted_paths() == {WORK, PROJECT}
    block = render_budget_block(budget)
    assert "work experience 40%, projects 60%" in block
    assert "Project entries:" in block and PROJECT in block


def test_an_under_filled_page_grows_and_keeps_the_share() -> None:
    budget = _plan(_data(), 50, 1, 0.75)

    work, project = _target_lines(budget)
    assert budget.status == "under"
    assert work + project == 10 + budget.delta_lines
    assert abs(work - project) <= 1


def test_an_over_long_page_drops_rows_from_the_oversized_section_only() -> None:
    data = _data(work=12, project=12)
    budget = _plan(data, 80, 2, 0.05)

    work, project = _target_lines(budget)
    assert budget.status == "over"
    assert budget.drops and {key[0] for key in budget.drops} == {"personalProjects"}
    assert work > project >= 1
    trimmed = budget.apply_drops(data)
    assert len(trimmed["personalProjects"][0]["description"]) >= 1


def test_what_one_section_cannot_take_goes_to_the_other() -> None:
    # Work may only reach the user's cap of 7 rows, so projects take the rest.
    budget = _plan(_data(), 90, 1, 0.75, max_rows_per_entry=7)

    entry = budget.entry(WORK)
    work, project = _target_lines(budget)
    assert entry is not None and entry.target_rows == 7
    assert work < 0.9 * (work + project)
    assert work + project == 10 + budget.delta_lines


def test_a_section_never_goes_below_one_row_per_entry() -> None:
    budget = _plan(_data(work=1, project=8), 10)

    work = budget.entry(WORK)
    assert work is not None
    assert work.target_rows == 1


def test_project_rewrites_are_accepted_only_when_they_are_budgeted() -> None:
    data = _data()
    rows = [*_rows("Wrote module", 4), "Added tests", "Wrote the docs"]

    balanced = accept_rewrite_rows(data, {PROJECT: rows}, _plan(data, 40))
    assert balanced.accepted == [PROJECT]
    assert balanced.data["personalProjects"][0]["description"] == rows
    assert entry_indexes(balanced.accepted) == set()  # business layout: work only

    unbalanced = accept_rewrite_rows(data, {PROJECT: rows}, _plan(data, None))
    assert unbalanced.reverted == {PROJECT: REASON_NOT_BUDGETED}


def test_business_paragraphs_stay_on_work_entries() -> None:
    data = _data()
    budget = _plan(data, 40, business_layout=True)
    rows = [*_rows("Wrote module", 4), "Added tests", "Wrote the docs"]

    result = accept_rewrite_rows(data, {PROJECT: rows}, budget, business_layout=True)

    assert result.data["personalProjects"][0]["descriptionStyles"] == ["bullet"] * 6


def test_section_split_reports_work_share_of_the_lines() -> None:
    assert section_split(_data(work=6, project=4)) == 60
    assert section_split(_data(project=0)) is None


@pytest.mark.parametrize("share", [0, 5, 45, 95, 100])
def test_shares_outside_ten_steps_of_ten_to_ninety_are_rejected(share: int) -> None:
    with pytest.raises(ValidationError):
        ImproveResumeRequest(resume_id="r", job_id="j", work_share=share)


@pytest.mark.parametrize(
    ("share", "counts", "expected"),
    [
        (None, (3, 1), (3, 2)),
        (60, (1, 1), (3, 2)),
        (60, (0, 0), (3, 2)),
        (40, (1, 1), (2, 3)),
        (10, (1, 1), (1, 5)),
        (90, (1, 1), (5, 1)),
        # More work entries do not push the balance toward work.
        (50, (3, 1), (2, 6)),
    ],
)
def test_wizard_bullet_targets(
    share: int | None, counts: tuple[int, int], expected: tuple[int, int]
) -> None:
    assert bullet_targets(share, *counts) == expected


def _draft(project_rows: int) -> dict[str, Any]:
    return {
        "title": "Backend Engineer",
        "summary": "Builds billing systems. Ready for platform work.",
        "workExperience": [
            {
                "index": 0,
                "title": "Engineer",
                "description": [f"Ran platform job {i}" for i in range(4)],
            }
        ],
        "personalProjects": [
            {
                "index": 0,
                "description": [f"Shipped feature {i}" for i in range(project_rows)],
            }
        ],
        "technicalSkills": ["Go"],
    }


async def test_create_mode_writes_project_rows_when_balancing() -> None:
    data = _data()
    budget = _plan(data, 40)
    llm = AsyncMock(return_value=_draft(6))

    with patch("app.services.resume_creator.complete_json", new=llm):
        draft, _checks = await generate_created_content(
            master_data=data,
            job_description="Go backend",
            job_keywords={},
            sample_text="sample",
            profile=PROFILE,
            language="en",
            max_bullets_per_entry=None,
            budget=budget,
        )

    call = llm.await_args_list[0]
    assert '"personalProjects"' in call.kwargs["prompt"]
    assert "Tracker" in call.kwargs["prompt"]
    with pytest.raises(ValueError):  # the rows are now required
        call.kwargs["response_validator"]({**_draft(6), "personalProjects": []})

    merged = merge_created_content(
        data,
        draft,
        role_title="",
        max_bullets_per_entry=None,
        project_indices=budget.planned_project_indexes(),
    )
    assert len(merged["personalProjects"][0]["description"]) == 6
    assert merged["personalProjects"][0]["name"] == "Tracker"


async def test_create_mode_leaves_projects_alone_without_a_share() -> None:
    data = _data()
    llm = AsyncMock(return_value=_draft(6))

    with patch("app.services.resume_creator.complete_json", new=llm):
        draft, _checks = await generate_created_content(
            master_data=data,
            job_description="Go backend",
            job_keywords={},
            sample_text="sample",
            profile=PROFILE,
            language="en",
            max_bullets_per_entry=None,
            budget=_plan(data, None),
        )

    assert '"personalProjects"' not in llm.await_args_list[0].kwargs["prompt"]
    merged = merge_created_content(
        data, draft, role_title="", max_bullets_per_entry=None
    )
    assert merged["personalProjects"] == data["personalProjects"]


async def test_the_create_length_repair_keeps_the_balance() -> None:
    data = _data()
    llm = AsyncMock(return_value=_draft(6))

    with patch("app.services.resume_creator.complete_json", new=llm):
        repaired = await repair_created_length(
            data=data,
            layout=LayoutMeasurement(pages=1, last_page_fill=0.75),
            status="under",
            target_pages=1,
            profile=PROFILE,
            sample_text="sample",
            job_description="Go backend",
            job_keywords={},
            language="en",
            max_bullets_per_entry=None,
            description_format="bullet",
            work_share=40,
        )

    prompt = llm.await_args_list[0].kwargs["prompt"]
    assert "Project entries:" in prompt and '"personalProjects"' in prompt
    assert repaired is not None
    assert len(repaired["personalProjects"][0]["description"]) == 6
