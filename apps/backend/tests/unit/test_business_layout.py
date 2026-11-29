"""Business paragraph layout: markers, results, sources and full-width spaces."""

from app.services.business_layout import (
    SEPARATOR_CJK,
    SEPARATOR_LATIN,
    apply_business_layout,
    has_separator,
    is_laid_out,
    layout_entry,
    layout_rows,
)
from app.services.content_budget import count_units
from app.services.page_fit import row_text_key
from app.services.writing_quality import scrub_em_dashes

FW = "\u3000"


def test_inline_arrow_becomes_two_full_width_spaces() -> None:
    rows = ["负责开发手机自动化 Agent，减少人工操作， -> 成功率从 78% 提升至 93%。"]
    assert layout_rows(rows) == [
        f"负责开发手机自动化 Agent，减少人工操作。{FW}{FW}成功率从 78% 提升至 93%。"
    ]


def test_unicode_arrows_and_trailing_punctuation_are_handled() -> None:
    assert layout_rows(["做了 A；→ 效果 B"]) == [f"做了 A。{FW}{FW}效果 B"]
    assert layout_rows(["做了 A。➜效果 B"]) == [f"做了 A。{FW}{FW}效果 B"]


def test_separator_in_any_spelling_is_normalised() -> None:
    expected = [f"做了 A。{FW}{FW}效果 B。"]
    assert layout_rows(["做了 A。  效果 B。"]) == expected
    assert layout_rows([f"做了 A。{FW}效果 B。"]) == expected
    assert layout_rows([f"做了 A。{FW}{FW}效果 B。"]) == expected
    # One ASCII space after a full stop is ordinary text, not a separator.
    assert layout_rows(["做了 A。 效果 B。"]) == ["做了 A。 效果 B。"]


def test_standalone_arrow_row_folds_into_the_row_above() -> None:
    rows = ["- 开发任务调度系统，实现故障恢复。", "-> 吞吐量从 180 提升至 320"]
    assert layout_rows(rows) == [
        f"开发任务调度系统，实现故障恢复。{FW}{FW}吞吐量从 180 提升至 320"
    ]


def test_first_row_arrow_is_plain_text_without_the_arrow() -> None:
    assert layout_rows(["-> 吞吐量提升", "- 做了 B"]) == ["吞吐量提升", "做了 B"]


def test_source_rows_and_trailing_source_parentheses_are_removed() -> None:
    rows = [
        "做了 A。-> 成效 B。",
        "-> 出处：Agent 评估报告，200 台测试设备",
        "做了 C，成效 D（来源：压测报告）",
    ]
    assert layout_rows(rows) == [f"做了 A。{FW}{FW}成效 B。", "做了 C，成效 D"]
    # English text gets the Latin separator, and its source parenthesis goes too.
    english = layout_rows(["Built E. -> Cut cost 20%. (Source: finance report)"])
    assert english == [f"Built E{SEPARATOR_LATIN}Cut cost 20%."]


def test_arrow_glued_to_a_word_is_not_a_result_marker() -> None:
    assert layout_rows(["Walk the list via ptr->next until null"]) == [
        "Walk the list via ptr->next until null"
    ]


def test_full_width_source_parenthesis_is_removed() -> None:
    assert layout_rows(["做了 A，成效 B 提升 20%（出处：月报）。"]) == [
        "做了 A，成效 B 提升 20%"
    ]


def test_list_markers_are_stripped_even_without_a_space() -> None:
    assert layout_rows(["-负责 A", "* 参与 B", "1. 完成 C"]) == [
        "负责 A",
        "参与 B",
        "完成 C",
    ]
    # A leading minus before a digit is a number, not a marker.
    assert layout_rows(["-5% 延迟"]) == ["-5% 延迟"]


def test_em_dashes_are_scrubbed() -> None:
    assert layout_rows(["做了 A — 很快 -> 成效 B"]) == [f"做了 A, 很快。{FW}{FW}成效 B"]


def test_english_separator_survives_html_whitespace_collapse() -> None:
    [paragraph] = layout_rows(["Built the scheduler -> Cut retries 31%"])
    assert paragraph == f"Built the scheduler{SEPARATOR_LATIN}Cut retries 31%"
    # No-break space keeps the gap visible; two ASCII spaces would collapse to one.
    assert "\u00a0" in paragraph


def test_paragraph_without_result_stays_a_plain_sentence() -> None:
    assert layout_rows(["负责 Android 应用逆向分析，梳理接口调用流程。"]) == [
        "负责 Android 应用逆向分析，梳理接口调用流程。"
    ]


def test_layout_is_idempotent() -> None:
    rows = [
        "- 做了 A -> 成效 B",
        "-> 出处：报告",
        "- 做了 C。",
        "Built D -> Cut 20%",
    ]
    once = layout_rows(rows)
    assert layout_rows(once) == once
    assert layout_rows(layout_rows(once)) == once


def test_layout_entry_sets_plain_styles_of_equal_length() -> None:
    entry = {
        "description": ["- 做了 A -> 成效 B", "-> 出处：x", "- 做了 C"],
        "descriptionStyles": ["bullet", "result", "bullet"],
    }
    assert layout_entry(entry) is True
    assert entry["description"] == [f"做了 A。{FW}{FW}成效 B", "做了 C"]
    assert entry["descriptionStyles"] == ["plain", "plain"]
    assert is_laid_out(entry)


def test_layout_entry_skips_condensed_and_empty_entries() -> None:
    condensed = {
        "description": ["- a"],
        "descriptionStyles": ["bullet"],
        "condensed": True,
    }
    assert layout_entry(condensed) is False
    assert condensed["description"] == ["- a"]
    assert layout_entry({"description": []}) is False
    assert layout_entry({"description": ["  ", "-> 出处：x"]}) is False


def test_apply_business_layout_copies_and_can_limit_entries() -> None:
    data = {
        "workExperience": [
            {
                "description": ["- 做了系统 -> 提升效果"],
                "descriptionStyles": ["bullet"],
            },
            {
                "description": ["- 做了平台 -> 降低成本"],
                "descriptionStyles": ["bullet"],
            },
        ]
    }
    result = apply_business_layout(data, entries={1})
    assert result["workExperience"][0]["description"] == ["- 做了系统 -> 提升效果"]
    assert result["workExperience"][1]["descriptionStyles"] == ["plain"]
    # The input is untouched.
    assert data["workExperience"][1]["description"] == ["- 做了平台 -> 降低成本"]
    both = apply_business_layout(data)
    assert both["workExperience"][0]["description"] == [f"做了系统。{FW}{FW}提升效果"]


def test_is_laid_out_rejects_bullets_arrows_and_style_mismatch() -> None:
    assert not is_laid_out({"description": ["做了 A"], "descriptionStyles": ["bullet"]})
    assert not is_laid_out({"description": ["做了 A"]})
    assert not is_laid_out({"description": ["-> 成效"], "descriptionStyles": ["plain"]})
    assert is_laid_out({"description": ["做了 A"], "descriptionStyles": ["plain"]})


def test_has_separator() -> None:
    assert has_separator(f"做了 A。{FW}{FW}成效 B")
    assert has_separator(f"Built A{SEPARATOR_LATIN}Cut 20%")
    assert not has_separator("做了 A。成效 B")


def test_full_width_spaces_survive_downstream_text_handling() -> None:
    paragraph = f"做了 A。{FW}{FW}成效 B。"
    # scrub_em_dashes only squeezes ASCII blanks.
    assert scrub_em_dashes(paragraph) == paragraph
    # page-fit row matching and unit counting treat the gap as whitespace.
    assert row_text_key(paragraph) == "做了 A。 成效 B。"
    assert count_units(paragraph, True) == len("做了A。成效B。")
    assert SEPARATOR_CJK == "。" + FW + FW
