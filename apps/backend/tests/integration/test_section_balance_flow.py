"""Tailor and create previews with a requested work / projects balance.

Every LLM boundary is mocked (no network) and no page target is set, so nothing is
rendered: the balance is planned on estimated lines.
"""

import json
from collections.abc import AsyncIterator
from contextlib import ExitStack
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.schemas.models import (
    BulletSelectionSummary,
    ImproveDiffResult,
    ResumeChange,
    ResumeData,
)
from app.services.page_fit import LayoutMeasurement
from app.services.tailor_selection import SelectionOutcome

WORK_ROWS = [f"Built billing service {i} for the platform team" for i in range(6)]
PROJECT_ROWS = [f"Wrote tracker module {i} in Python" for i in range(2)]
NEW_PROJECT_ROWS = [
    *PROJECT_ROWS,
    "Added Redis caching to the tracker",
    "Documented the tracker setup",
    "Covered the tracker with tests",
]


@pytest.fixture
async def master(isolated_db: Any) -> dict[str, Any]:
    data = ResumeData.model_validate(
        {
            "personalInfo": {"name": "Jane Doe", "title": "Engineer"},
            "summary": "Backend engineer.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Engineer",
                    "company": "Acme",
                    "years": "2021 - Present",
                    "description": WORK_ROWS,
                }
            ],
            "personalProjects": [
                {
                    "id": 1,
                    "name": "Tracker",
                    "role": "Author",
                    "years": "2023",
                    "description": PROJECT_ROWS,
                }
            ],
            "additional": {"technicalSkills": ["Python", "Redis"]},
        }
    ).model_dump()
    return await isolated_db.create_resume_atomic_master(
        content=json.dumps(data),
        content_type="json",
        filename="master.json",
        processed_data=data,
        processing_status="ready",
    )


@pytest.fixture
async def job(isolated_db: Any, master: dict[str, Any]) -> dict[str, Any]:
    return await isolated_db.create_job(
        "Backend engineer: Python, Redis", master["resume_id"]
    )


@pytest.fixture
async def client(isolated_db: Any) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


@pytest.fixture
def diffs() -> Any:
    """The mocked AI boundaries; yields the first-generation mock."""
    generate = AsyncMock(
        return_value=ImproveDiffResult(
            changes=[
                ResumeChange(
                    path="personalProjects[0].description",
                    action="rewrite_rows",
                    original=None,
                    value=NEW_PROJECT_ROWS,
                    reason="balance",
                )
            ]
        )
    )
    keywords = {"keywords": ["Python"], "required_skills": [], "preferred_skills": []}
    created = {
        "title": "Backend Engineer",
        "summary": "Builds billing systems. Ready for platform work.",
        "workExperience": [
            {"index": 0, "title": "Engineer", "description": WORK_ROWS[:3]}
        ],
        "personalProjects": [{"index": 0, "description": NEW_PROJECT_ROWS}],
        "technicalSkills": ["Python"],
    }
    with ExitStack() as stack:
        for target, mock in (
            (
                "app.routers.resumes.extract_job_keywords",
                AsyncMock(return_value=keywords),
            ),
            (
                "app.routers.resumes.generate_skill_target_plan",
                AsyncMock(return_value={"accepted": [], "rejected": []}),
            ),
            ("app.routers.resumes.generate_resume_diffs", generate),
            (
                "app.routers.resumes.refine_resume",
                AsyncMock(side_effect=RuntimeError("refinement disabled")),
            ),
            (
                "app.routers.resumes.generate_resume_title",
                AsyncMock(return_value="Backend Engineer"),
            ),
            (
                "app.routers.resumes.generate_created_content",
                AsyncMock(return_value=(created, [])),
            ),
            (
                "app.services.writing_loop.complete_json",
                AsyncMock(return_value={"bullets": []}),
            ),
        ):
            stack.enter_context(patch(target, new=mock))
        stack.enter_context(
            patch(
                "app.routers.resumes.verify_skill_target_plan",
                return_value={"accepted": [], "rejected": []},
            )
        )
        yield generate


async def _preview(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    **extra: Any,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/resumes/improve/preview",
        json={"resume_id": master["resume_id"], "job_id": job["job_id"], **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _confirm(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    data: dict[str, Any],
) -> Any:
    return await client.post(
        "/api/v1/resumes/improve/confirm",
        json={
            "resume_id": master["resume_id"],
            "job_id": job["job_id"],
            "preview_id": data["preview_id"],
            "improved_data": data["resume_preview"],
            "improvements": data["improvements"],
        },
    )


async def test_tailor_lengthens_projects_and_confirm_accepts_it(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    diffs: AsyncMock,
) -> None:
    data = await _preview(client, master, job, work_share=40)

    assert "Project entries:" in diffs.await_args_list[0].kwargs["length_budget"]
    project = data["resume_preview"]["personalProjects"][0]
    assert project["description"] == NEW_PROJECT_ROWS
    assert data["length_fit"]["work_share_requested"] == 40
    assert 0 < data["length_fit"]["work_share"] < 100
    response = await _confirm(client, master, job, data)
    assert response.status_code == 200, response.text


async def test_light_nudge_ignores_the_balance(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    diffs: AsyncMock,
) -> None:
    data = await _preview(client, master, job, prompt_id="nudge", work_share=40)

    assert "length_budget" not in diffs.await_args_list[0].kwargs
    assert data["resume_preview"]["personalProjects"][0]["description"] == PROJECT_ROWS
    assert data["length_fit"] is None


async def test_create_rewrites_projects_warns_and_confirms(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    diffs: AsyncMock,
) -> None:
    data = await _preview(
        client,
        master,
        job,
        prompt_id="create",
        style_sample_id="senior_fullstack_zh",
        work_share=40,
    )

    project = data["resume_preview"]["personalProjects"][0]
    assert project["description"] == NEW_PROJECT_ROWS
    assert any("Project bullets" in warning for warning in data["warnings"])
    assert data["length_fit"]["work_share_requested"] == 40
    response = await _confirm(client, master, job, data)
    assert response.status_code == 200, response.text


def _fill_by_row_count(data: dict[str, Any], _page_fit: Any) -> LayoutMeasurement:
    """The master's 8 rows fill the page to 95%."""
    rows = sum(
        len(entry["description"])
        for section in ("workExperience", "personalProjects")
        for entry in data[section]
    )
    return LayoutMeasurement(pages=1, last_page_fill=rows * 0.95 / 8)


async def _keep_all_bullets(**kwargs: Any) -> SelectionOutcome:
    return SelectionOutcome(
        data=kwargs["source_data"],
        summary=BulletSelectionSummary(
            max_per_entry=None,
            max_pages=1,
            bullets_before=8,
            bullets_after=8,
            trimmed_for_fit=0,
            scoring="llm",
            final_pages=1,
            page_fit="fits",
        ),
        scores={},
        warnings=[],
    )


async def test_the_page_target_wins_over_the_balance(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    diffs: AsyncMock,
) -> None:
    """A project bullet is dropped for the balance, but the work entry does not grow,
    so the bullet comes back to fill the page."""
    diffs.return_value = ImproveDiffResult(changes=[])
    with (
        patch("app.routers.resumes.run_bullet_selection", new=_keep_all_bullets),
        patch(
            "app.services.length_flow.measure_layout_within_budget",
            new=AsyncMock(side_effect=_fill_by_row_count),
        ),
    ):
        data = await _preview(client, master, job, work_share=90, page_fit={})

    assert data["resume_preview"]["personalProjects"][0]["description"] == PROJECT_ROWS
    assert data["length_fit"]["status"] == "fit"
    assert data["length_fit"]["work_share_requested"] == 90
    assert data["length_fit"]["work_share"] == 75
    assert diffs.await_count == 1
    response = await _confirm(client, master, job, data)
    assert response.status_code == 200, response.text
