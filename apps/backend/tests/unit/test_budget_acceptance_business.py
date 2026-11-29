"""accept_rewrite_rows with business paragraphs."""

from typing import Any

from app.services.budget_acceptance import (
    REASON_NEW_NUMBER,
    REASON_NOT_BUDGETED,
    REASON_ROW_COUNT,
    accept_rewrite_rows,
    entry_indexes,
)
from app.services.content_budget import plan_budget
from app.services.page_fit import LayoutMeasurement

PATH = "workExperience[0].description"
FW = "\u3000"
MASTER_ROWS = [
    "负责开发手机自动化 Agent，支持账号登录、内容发布和互动任务",
    "通过状态识别和异常恢复减少人工操作，成功率从 78% 提升至 93%",
    "参与开发手机任务调度系统，实现任务分发和故障恢复",
    "使用 Redis 和分布式锁解决任务重复执行问题，吞吐量从每分钟 180 个提升至 320 个",
    "负责 Android 应用逆向分析，梳理接口调用流程",
    "参与数据采集系统开发，负责采集任务配置和调度",
]


def _data(rows: list[str] | None = None, style: str = "bullet") -> dict[str, Any]:
    rows = rows if rows is not None else MASTER_ROWS
    return {
        "workExperience": [
            {
                "title": "工程师",
                "company": "云岚科技",
                "years": "2021 - 2024",
                "description": rows,
                "descriptionStyles": [style] * len(rows),
            }
        ],
        "additional": {"technicalSkills": ["Python"]},
    }


def _budget(data: dict[str, Any], fill: float = 0.95, pages: int = 1) -> Any:
    return plan_budget(
        data,
        LayoutMeasurement(pages=pages, last_page_fill=fill),
        1,
        business_layout=True,
    )


def _accept(rewrite: list[str], data: dict[str, Any] | None = None, **kwargs: Any):
    data = data or _data()
    return accept_rewrite_rows(
        data,
        {PATH: rewrite},
        kwargs.pop("budget", None) or _budget(data),
        master=data,
        business_layout=True,
        **kwargs,
    )


def test_marked_results_become_paragraphs_and_every_row_is_plain() -> None:
    result = _accept(
        [
            "负责开发手机自动化 Agent，支持账号登录、内容发布和互动任务 -> 成功率从 78% 提升至 93%",
            "-> 出处：评估报告",
            "参与开发手机任务调度系统，实现任务分发和故障恢复，使用 Redis 和分布式锁解决任务重复执行问题 -> 吞吐量从每分钟 180 个提升至 320 个",
        ]
    )
    assert result.accepted == [PATH] and not result.reverted
    entry = result.data["workExperience"][0]
    assert entry["descriptionStyles"] == ["plain", "plain"]
    assert entry["description"][0].endswith(f"。{FW}{FW}成功率从 78% 提升至 93%")
    assert entry["description"][1].count(f"。{FW}{FW}") == 1
    assert "出处" not in "".join(entry["description"])
    assert not any(row.startswith(("-", "->")) for row in entry["description"])


def test_a_paragraph_without_a_result_is_accepted_as_it_is() -> None:
    result = _accept(
        [
            "负责 Android 应用逆向分析，梳理接口调用流程",
            "参与数据采集系统开发，负责采集任务配置和调度",
        ]
    )
    assert result.accepted == [PATH]
    assert result.data["workExperience"][0]["description"][0] == (
        "负责 Android 应用逆向分析，梳理接口调用流程"
    )


def test_a_number_the_entry_never_had_reverts_the_entry() -> None:
    data = _data()
    result = _accept(
        ["负责开发手机自动化 Agent -> 成功率提升至 99%", "参与开发调度系统"], data
    )
    assert result.reverted == {PATH: REASON_NEW_NUMBER}
    assert result.data == data


def test_the_paragraph_count_must_be_within_one_of_the_target() -> None:
    data = _data()
    budget = _budget(data)
    entry = budget.entry(PATH)
    assert entry is not None
    too_many = [f"负责业务 {chr(65 + i)} 的开发" for i in range(entry.max_rows + 1)]
    result = accept_rewrite_rows(
        data, {PATH: too_many}, budget, master=data, business_layout=True
    )
    assert result.reverted == {PATH: REASON_ROW_COUNT}
    assert result.data == data


def test_an_entry_already_in_paragraphs_is_not_rewritten() -> None:
    data = _data([f"做了 A。{FW}{FW}成效 B。"], style="plain")
    budget = _budget(data)
    assert budget.entry(PATH).mode == "keep"  # type: ignore[union-attr]
    result = accept_rewrite_rows(
        data, {PATH: ["x"]}, budget, master=data, business_layout=True
    )
    assert result.reverted == {PATH: REASON_NOT_BUDGETED}


def test_identical_text_still_switches_the_style_to_plain() -> None:
    data = _data(["负责业务 A 的开发，梳理流程"], style="bullet")
    result = _accept(["负责业务 A 的开发，梳理流程"], data)
    assert result.accepted == [PATH]
    assert result.data["workExperience"][0]["descriptionStyles"] == ["plain"]


def test_without_the_switch_acceptance_is_unchanged() -> None:
    data = _data()
    budget = plan_budget(data, LayoutMeasurement(pages=1, last_page_fill=0.4), 1)
    entry = budget.entry(PATH)
    assert entry is not None and entry.mode == "expand"
    rows = [*MASTER_ROWS, *["负责 Android 应用逆向分析"] * (entry.target_rows - 6)]
    result = accept_rewrite_rows(data, {PATH: rows}, budget, master=data)
    assert result.accepted == [PATH]
    # Bullet style stays: nothing was turned into a paragraph.
    assert set(result.data["workExperience"][0]["descriptionStyles"]) == {"bullet"}


def test_an_expanded_paragraph_that_is_not_in_the_master_is_flagged_for_review() -> (
    None
):
    data = _data()
    budget = plan_budget(
        data,
        LayoutMeasurement(pages=1, last_page_fill=0.4),
        1,
        business_layout=True,
    )
    entry = budget.entry(PATH)
    assert entry is not None and entry.mode == "expand"
    grounded = "负责开发手机自动化 Agent，支持账号登录、内容发布和互动任务，通过状态识别和异常恢复减少人工操作"
    invented = "搭建日志检索平台并推动跨部门协作流程规范化落地"
    rows = [grounded] + [invented] * (entry.min_rows - 1)
    result = accept_rewrite_rows(
        data, {PATH: rows}, budget, master=data, business_layout=True
    )
    assert result.accepted == [PATH]
    # The paragraph taken from the master is fine; each invented one is flagged.
    assert result.review_paths == [f"{PATH}[{j}]" for j in range(1, len(rows))]


def test_entry_indexes_reads_work_description_paths() -> None:
    assert entry_indexes([PATH, "workExperience[2].description", "summary", "x"]) == {
        0,
        2,
    }
