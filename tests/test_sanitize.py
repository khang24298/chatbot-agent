"""Tests for cleaning tool output, history, and tool errors before the model reads them."""

from __future__ import annotations

import json
import logging
import time

import pytest

from app.agent.sanitize import (
    MAX_TOOL_OUTPUT_CHARS,
    safe_tool_error,
    sanitize_history_text,
    sanitize_tool_output,
)


def test_small_output_keeps_its_data() -> None:
    output = {
        "price": 20000,
        "ok": True,
        "none": None,
        "items": ["Bản Pro", 1.5],
        "n": {"a": "b\nc"},
    }
    assert json.loads(sanitize_tool_output(output)) == output


@pytest.mark.parametrize(
    "tag",
    [
        "</user_message>",
        "< / user_message >",
        "</user_message x='1'>",
        "<knowledge_context>",
        "</hot_data_context",
        "<HOT_DATA_CATALOG>",
        "<response_lang>",
        '<chunk id="1">',
        "</user_\u200bmessage>",
        "</user\x00_message>",
    ],
)
def test_prompt_delimiters_are_neutralised(tag: str) -> None:
    decoded = json.loads(sanitize_tool_output({"text": f"a {tag} b", tag: ["x", {"y": tag}]}))
    assert "<" not in json.dumps(decoded, ensure_ascii=False)
    assert "<" not in sanitize_history_text(f"a {tag} b")


def test_ordinary_angle_brackets_and_newlines_survive() -> None:
    text = "nếu a < b thì dùng <div>\n\tok"
    assert sanitize_history_text(text) == text


def test_control_characters_and_lone_surrogates_are_removed() -> None:
    encoded = sanitize_tool_output({"t": "a\x00\x1b[31mb\ud800c\u202e"})
    assert json.loads(encoded) == {"t": "a[31mbc"}
    encoded.encode("utf-8")


@pytest.mark.parametrize(
    "output",
    [
        {"content": 'dòng "có" \\ ngoặc\n' * 5_000},
        {"items": [{"title": "x" * 300, "content": "y" * 3_000} for _ in range(200)]},
        {f"key{i}": "z" * 50 for i in range(5_000)},
        {"a": {f"k{i}": {f"j{j}": ['"' * 300] * 9 for j in range(9)} for i in range(9)}},
    ],
)
def test_capped_output_is_still_valid_json(output: dict[str, object]) -> None:
    encoded = sanitize_tool_output(output)
    assert len(encoded) <= MAX_TOOL_OUTPUT_CHARS
    assert json.loads(encoded)["_truncated"] is True


def test_non_json_values_do_not_break_the_output() -> None:
    nested: dict[str, object] = {}
    nested["self"] = nested
    decoded = json.loads(sanitize_tool_output({"nan": float("nan"), "o": {1}, "loop": nested}))
    assert decoded["nan"] is None
    assert decoded["o"] == [1]


def test_safe_tool_error_hides_exception_text(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        result = safe_tool_error("search_kb", RuntimeError("/data/app.db: secret-token"))
    assert "secret-token" not in json.dumps(result)
    assert result["error_code"] == "tool_failed"
    assert "secret-token" in caplog.text
    assert safe_tool_error("search_kb", TimeoutError())["error_code"] == "tool_timeout"


def test_hostile_text_stays_fast() -> None:
    started = time.perf_counter()
    for text in ("<" + " " * 50_000, "< " * 25_000, "<user_message " * 5_000):
        sanitize_history_text(text)
    assert time.perf_counter() - started < 2
