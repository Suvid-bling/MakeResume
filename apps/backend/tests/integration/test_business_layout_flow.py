"""Tailor preview and confirm with the business-paragraph switch.

Every LLM boundary is mocked (no network). The tests check what the preview returns,
that confirm accepts it, that the budget text reaches the first generation, and that
the switch costs no extra AI call (the writing critique is the only call it removes).
"""

import json
from collections.abc import AsyncIterator
from contextlib import ExitStack
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.schemas.models import ImproveDiffResult, ResumeChange, ResumeData

FW = "\u3000"
PATH = "workExperience[0].description"
# Short rows: each fills one line, so the entry is 6 lines = 2 paragraphs (1 to 3).
MASTER_ROWS = [
    "开发手机自动化 Agent，支持账号登录和内容发布",
    "通过状态识别和异常恢复减少人工操作，成功率从 78% 提升至 93%",
    "开发手机任务调度系统，实现任务分发",
    "用 Redis 分布式锁解决任务重复执行，吞吐量从 180 提升至 320",
    "负责 Android 应用逆向分析",
    "参与数据采集系统开发",
]
LAID_OUT = [
    "开发手机自动化 Agent，支持账号登录和内容发布，通过状态识别和异常恢复减少人工操作"
    f"。{FW}{FW}成功率从 78% 提升至 93%",
    "开发手机任务调度系统，实现任务分发，用 Redis 分布式锁解决任务重复执行"
    f"。{FW}{FW}吞吐量从 180 提升至 320",
    "负责 Android 应用逆向分析，参与数据采集系统开发",
]


def _master_data() -> dict[str, Any]:
    return ResumeData.model_validate(
        {
            "personalInfo": {
                "name": "林子墨",
                "title": "后端与 Agent 工程师",
                "email": "zimo@example.com",
            },
            "summary": "后端与 Agent 工程师，主要做手机自动化和调度系统。",
            "workExperience": [
                {
                    "id": 1,
                    "title": "后端与 Agent 工程师",
                    "company": "云岚科技",
                    "years": "2021 - Present",
                    "description": MASTER_ROWS,
                }
            ],
            "additional": {"technicalSkills": ["Python", "Redis"]},
        }
    ).model_dump()


@pytest.fixture
async def master(isolated_db: Any) -> dict[str, Any]:
    data = _master_data()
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
        "后端工程师：Python、Redis、手机自动化", master["resume_id"]
    )


@pytest.fixture
async def client(isolated_db: Any) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


class Boundaries:
    """The mocked AI boundaries of one test, so calls can be counted."""

    def __init__(self) -> None:
        self.keywords = AsyncMock(
            return_value={
                "keywords": ["Python"],
                "required_skills": ["Redis"],
                "preferred_skills": [],
            }
        )
        self.skill_plan = AsyncMock(return_value={"accepted": [], "rejected": []})
        self.diffs = AsyncMock(return_value=ImproveDiffResult(changes=[]))
        self.refine = AsyncMock(side_effect=RuntimeError("refinement disabled"))
        self.title = AsyncMock(return_value="后端工程师")
        # The writing critique and rewrite both go through this one function.
        self.writing = AsyncMock(return_value={"bullets": []})

    def counts(self) -> dict[str, int]:
        return {
            "keywords": self.keywords.await_count,
            "skill_plan": self.skill_plan.await_count,
            "diffs": self.diffs.await_count,
            "refine": self.refine.await_count,
            "writing": self.writing.await_count,
        }

    def rewrite(self, rows: list[str]) -> None:
        self.diffs.return_value = ImproveDiffResult(
            changes=[
                ResumeChange(
                    path=PATH,
                    action="rewrite_rows",
                    original=None,
                    value=rows,
                    reason="business layout",
                )
            ]
        )


@pytest.fixture
def ai() -> Any:
    boundaries = Boundaries()
    with ExitStack() as stack:
        for target, mock in (
            ("app.routers.resumes.extract_job_keywords", boundaries.keywords),
            ("app.routers.resumes.generate_skill_target_plan", boundaries.skill_plan),
            ("app.routers.resumes.generate_resume_diffs", boundaries.diffs),
            ("app.routers.resumes.refine_resume", boundaries.refine),
            ("app.routers.resumes.generate_resume_title", boundaries.title),
            ("app.services.writing_loop.complete_json", boundaries.writing),
        ):
            stack.enter_context(patch(target, new=mock))
        stack.enter_context(
            patch(
                "app.routers.resumes.verify_skill_target_plan",
                return_value={"accepted": [], "rejected": []},
            )
        )
        yield boundaries


async def _preview(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    **extra: Any,
) -> Any:
    return await client.post(
        "/api/v1/resumes/improve/preview",
        json={"resume_id": master["resume_id"], "job_id": job["job_id"], **extra},
    )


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


def _rows(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    entry = data["resume_preview"]["workExperience"][0]
    return entry["description"], entry["descriptionStyles"]


MARKED = [
    "开发手机自动化 Agent，支持账号登录和内容发布，通过状态识别和异常恢复减少人工操作"
    " -> 成功率从 78% 提升至 93%",
    "-> 出处：Agent 评估报告",
    "开发手机任务调度系统，实现任务分发，用 Redis 分布式锁解决任务重复执行"
    " -> 吞吐量从 180 提升至 320",
    "负责 Android 应用逆向分析，参与数据采集系统开发",
]


async def test_preview_returns_paragraphs_and_confirm_keeps_them(
    client: AsyncClient,
    master: dict[str, Any],
    job: dict[str, Any],
    ai: Boundaries,
    isolated_db: Any,
) -> None:
    ai.rewrite(MARKED)
    res = await _preview(client, master, job, business_layout=True)
    assert res.status_code == 200, res.text
    data = res.json()["data"]

    rows, styles = _rows(data)
    assert rows == LAID_OUT
    assert styles == ["plain"] * 3
    assert not any(row.startswith(("-", "->")) for row in rows)
    assert "出处" not in "".join(rows)

    # The budget text rode in the first generation prompt: no extra call.
    budget_text = ai.diffs.await_args.kwargs["length_budget"]
    assert "BUSINESS LAYOUT" in budget_text
    assert "Use only businesses, tools and numbers this entry already contains" in (
        budget_text
    )
    assert "may be invented" not in budget_text

    confirm = await _confirm(client, master, job, data)
    assert confirm.status_code == 200, confirm.text
    saved = await isolated_db.get_resume(confirm.json()["data"]["resume_id"])
    saved_entry = saved["processed_data"]["workExperience"][0]
    assert saved_entry["description"] == LAID_OUT
    assert saved_entry["descriptionStyles"] == ["plain"] * 3
    # The master is untouched.
    stored = await isolated_db.get_resume(master["resume_id"])
    assert stored["processed_data"]["workExperience"][0]["description"] == MASTER_ROWS


async def test_the_switch_adds_no_ai_call_and_removes_the_writing_critique(
    client: AsyncClient, master: dict[str, Any], job: dict[str, Any], ai: Boundaries
) -> None:
    off = await _preview(client, master, job)
    assert off.status_code == 200, off.text
    off_counts = ai.counts()
    assert off_counts["writing"] == 1  # the critic
    assert "length_budget" not in ai.diffs.await_args.kwargs
    rows, styles = _rows(off.json()["data"])
    assert rows == MASTER_ROWS and set(styles) == {"bullet"}

    for mock in (ai.keywords, ai.skill_plan, ai.diffs, ai.refine, ai.writing):
        mock.reset_mock()
    ai.rewrite(MARKED)
    on = await _preview(client, master, job, business_layout=True)
    assert on.status_code == 200, on.text
    on_counts = ai.counts()

    assert on_counts["writing"] == 0
    # The job's keywords are cached by the first preview, so only "no more" holds.
    assert on_counts["keywords"] <= off_counts["keywords"]
    for name in ("skill_plan", "diffs", "refine"):
        assert on_counts[name] == off_counts[name], name


async def test_an_entry_with_a_new_number_keeps_its_original_rows(
    client: AsyncClient, master: dict[str, Any], job: dict[str, Any], ai: Boundaries
) -> None:
    ai.rewrite(["开发手机自动化 Agent -> 成功率提升至 99%", "参与数据采集系统开发"])
    res = await _preview(client, master, job, business_layout=True)
    assert res.status_code == 200, res.text
    rows, styles = _rows(res.json()["data"])
    assert rows == MASTER_ROWS
    assert set(styles) == {"bullet"}


async def test_too_many_paragraphs_keep_the_original_rows(
    client: AsyncClient, master: dict[str, Any], job: dict[str, Any], ai: Boundaries
) -> None:
    ai.rewrite([f"负责业务 {chr(65 + i)} 的开发" for i in range(5)])
    res = await _preview(client, master, job, business_layout=True)
    assert res.status_code == 200, res.text
    rows, _ = _rows(res.json()["data"])
    assert rows == MASTER_ROWS


async def test_light_nudge_ignores_the_switch(
    client: AsyncClient, master: dict[str, Any], job: dict[str, Any], ai: Boundaries
) -> None:
    res = await _preview(client, master, job, business_layout=True, prompt_id="nudge")
    assert res.status_code == 200, res.text
    assert "length_budget" not in ai.diffs.await_args.kwargs
    rows, styles = _rows(res.json()["data"])
    assert rows == MASTER_ROWS and set(styles) == {"bullet"}
    assert ai.writing.await_count == 1  # unchanged: the critic still runs
