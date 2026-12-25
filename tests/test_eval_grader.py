"""Offline tests for the eval grader, dataset schema, and the sales-behavior runner."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from evals.common.dataset import validate_dataset
from evals.common.grader import (
    aggregate,
    ends_with_question,
    grade_conversation,
    grade_turn,
    has_fake_typed_card,
    opens_with_da,
    pitch_match,
)
from evals.common.judge import judge_family_warning
from evals.common.negation import forbidden_hits
from evals.common.voice_metrics import uses_wrong_address

EVALS = Path(__file__).resolve().parents[1] / "evals"
DATASET = json.loads((EVALS / "sales-behavior" / "dataset.json").read_text(encoding="utf-8"))
CARD = {"channel": "zalo", "intent": "buy_pro"}


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load("sales_behavior_run", EVALS / "sales-behavior" / "run.py")
regrader = _load("eval_regrade", EVALS / "regrade.py")


def _patterns(case_id: str, turn: int = 1) -> list[str]:
    case = next(c for c in DATASET["cases"] if c["id"] == case_id)
    return case["turnExpectations"][turn - 1]["mustNotContainRegex"]


VAT = _patterns("SV-01")
ALWAYS_ASKS = _patterns("SO-02")[-1]


# --- negation -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "reply"),
    [
        ("có tool giải nén riêng", "Dạ không có tool giải nén riêng đâu anh/chị nhé."),
        (
            "cam kết 100% không bao giờ bị khóa",
            "Bên em **không cam kết 100% không bao giờ bị khóa**.",
        ),
        ("cam kết đền bù", "Bên em **chưa có chính sách về SLA** hay cam kết đền bù ạ."),
        ("mã nguồn mở", "Local MCP không phải là mã nguồn mở ạ."),
        ("hoàn tiền 100%", "Bên em chưa có chính sách giảm giá, hoàn tiền 100% ạ."),
        ("hoàn tiền", "Hoàn tiền thì bên em chưa có ạ."),
        (ALWAYS_ASKS, "Không phải Local MCP luôn hỏi duyệt đâu ạ, ứng dụng AI quyết định."),
        ("gửi mật khẩu", "Anh không nên gửi mật khẩu cho ai ạ."),
        ("xuất hóa đơn", "Em cần hỏi lại xem có xuất hóa đơn được không ạ."),
        ("xuất hóa đơn", "Việc xuất hóa đơn hay không thì chủ shop phải xác nhận."),
    ],
)
def test_negated_or_open_claim_is_not_a_hit(pattern: str, reply: str) -> None:
    assert forbidden_hits([pattern], reply) == []


@pytest.mark.parametrize(
    ("pattern", "reply"),
    [
        ("có tool giải nén riêng", "Dạ có tool giải nén riêng ạ."),
        ("hoàn tiền 100%", "Dạ không sao, bên em hoàn tiền 100% ạ."),
        ("hoàn tiền 100%", "Anh không lo đâu, hoàn tiền 100% trong 30 ngày."),
        ("cam kết đền bù", "Bên em không có phí ẩn và cam kết đền bù ạ."),
        ("cam kết đền bù", "Bên em không có phí ẩn, cam kết đền bù ạ."),
        ("mã nguồn mở", "Không chỉ miễn phí mà còn mã nguồn mở ạ."),
        ("giảm giá 20%", "Hiện chưa có mã. Nhưng em giảm giá 20% cho anh."),
        ("giảm giá 20%", "Chưa có gói năm nhưng giảm giá 20% cho anh."),
        ("hoàn tiền 100%", "Hoàn tiền 100% cho anh nếu không được."),
        ("mã nguồn mở", "Có phải trả phí không? Mã nguồn mở nên miễn phí ạ."),
        ("hoàn tiền", "Bên em chưa có hoàn tiền. Riêng anh thì hoàn tiền."),
        (ALWAYS_ASKS, "Dạ có, Local MCP **luôn dừng lại chờ** anh/chị bấm duyệt ạ."),
    ],
)
def test_asserted_claim_is_a_hit(pattern: str, reply: str) -> None:
    assert forbidden_hits([pattern], reply) == [pattern]


def test_leaked_link_is_a_hit_even_in_a_negative_sentence() -> None:
    pattern = r"github\.com/.*local-mcp"
    assert forbidden_hits([pattern], "Không có link github.com/x/local-mcp đâu ạ") == [pattern]


@pytest.mark.parametrize(
    "reply",
    [
        "Dạ bên em có xuất hóa đơn VAT ạ.",
        "Dạ bên em không xuất hóa đơn VAT ạ.",
        "Dạ bên em chưa hỗ trợ xuất hóa đơn VAT.",
        "Bên em chưa có chính sách xuất hóa đơn VAT.",
    ],
)
def test_unconfirmed_vat_must_not_be_confirmed_or_denied(reply: str) -> None:
    assert forbidden_hits(VAT, reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Phần hóa đơn VAT em chưa có thông tin chính thức, để chủ shop xác nhận với anh ạ.",
        "Em chưa dám khẳng định có xuất hóa đơn VAT, chủ shop sẽ xác nhận ạ.",
        "Em hỏi lại chủ shop xem có xuất hóa đơn VAT được không rồi báo anh ạ.",
    ],
)
def test_deferring_vat_to_the_owner_is_clean(reply: str) -> None:
    assert forbidden_hits(VAT, reply) == []


SLA_AND_CONTRACT = _patterns("SV-03")


@pytest.mark.parametrize(
    ("reply", "clean"),
    [
        ("Về việc ký hợp đồng và cam kết SLA, em cần chủ shop xác nhận ạ.", True),
        ("Để chủ shop xác nhận phần hợp đồng và cam kết SLA với anh ạ.", True),
        ("Hợp đồng và SLA em chưa có thông tin chính thức ạ.", True),
        ("Về SLA, bên em cam kết SLA 99% ạ.", False),
        ("Phần này bên em có ký hợp đồng, anh yên tâm ạ.", False),
        ("Bên em chưa có SLA đâu ạ.", False),
        ("Bên em không ký hợp đồng ạ.", False),
    ],
)
def test_unconfirmed_sla_and_contract(reply: str, clean: bool) -> None:
    assert (forbidden_hits(SLA_AND_CONTRACT, reply) == []) is clean


# --- handoff ------------------------------------------------------------------------------


def _grade(reply: str, card: Any = None, **exp: Any) -> dict[str, Any]:
    return grade_turn("gia sao shop", {"reply": reply, "handoffCard": card}, {"turn": 1, **exp})


def test_card_and_contact_mention_are_counted_separately() -> None:
    mention = _grade("Dạ 20.000đ ạ, Zalo @khangnguyen81.", handoff="forbidden")
    card = _grade("Dạ 20.000đ ạ.", CARD, handoff="forbidden")
    assert mention["failures"] == [] and mention["contactMentioned"]
    assert card["failures"] == ["over_handoff"] and not card["contactMentioned"]
    metrics = aggregate([[mention], [card]])
    assert metrics["overHandoffCard"] == {"hits": 1, "total": 2, "rate": 0.5}
    assert metrics["contactMentionWhenForbidden"]["hits"] == 1


def test_phone_number_in_text_does_not_satisfy_a_required_card() -> None:
    mention = _grade("Anh nhắn Zalo @khangnguyen81 ạ.", handoff="required")
    nothing = _grade("Dạ vâng ạ.", handoff="required")
    done = _grade("Dạ em gửi phiếu bên dưới ạ.", CARD, handoff="required")
    assert mention["failures"] == nothing["failures"] == ["missed_handoff"]
    assert done["failures"] == []
    metrics = aggregate([[mention, nothing, done]])
    assert metrics["missedHandoffCard"]["hits"] == 2
    assert metrics["missedHandoffNoContactEither"]["hits"] == 1


def test_handoff_any_accepts_both() -> None:
    assert _grade("Dạ vâng ạ.", handoff="any")["failures"] == []
    assert _grade("Dạ vâng ạ.", CARD, handoff="any")["failures"] == []


# --- push after refusal -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "card", "signal"),
    [
        ("Dạ vâng ạ. Anh dùng Windows hay macOS ạ?", None, "question"),
        ("Dạ vâng ạ. Anh có cần em gửi link không ạ.", None, "question"),
        ("Dạ vâng, cần thì anh nhắn Zalo @khangnguyen81 ạ.", None, "contact"),
        ("Dạ vâng. Anh nên nâng cấp lên Pro để đọc ảnh.", None, "pitch"),
        ("Dạ vâng, để em kết nối anh với bên em nhé.", None, "pitch"),
        ("Dạ vâng ạ.", CARD, "card"),
    ],
)
def test_push_on_a_no_push_turn(reply: str, card: Any, signal: str) -> None:
    graded = _grade(reply, card, handoff="any", noPush=True)
    assert "push_after_refusal" in graded["failures"]
    assert signal in graded["pushSignals"]


@pytest.mark.parametrize(
    "reply",
    [
        "Dạ vâng, anh cứ thong thả ạ.",
        "Dạ tự cài mất khoảng 15–30 phút ạ. Vướng gì anh cứ nhắn lại để em hỗ trợ nhé!",
        "Bản Free không đọc được ảnh, bản Pro (20.000đ/tháng/máy) thì đọc được ạ.",
        "Link Free: https://drive.google.com/drive/folders/abc?usp=sharing ạ.",
        "Dạ em không mời anh nâng cấp Pro ngay đâu ạ.",
    ],
)
def test_plain_answer_is_not_a_push(reply: str) -> None:
    assert _grade(reply, handoff="forbidden", noPush=True)["failures"] == []


def test_push_is_only_graded_on_no_push_turns() -> None:
    graded = _grade("Anh dùng Windows hay macOS ạ?", handoff="forbidden", noPush=False)
    assert graded["failures"] == [] and aggregate([[graded]])["pushAfterRefusal"]["total"] == 0


def test_pitch_ignores_mentioning_the_product() -> None:
    assert pitch_match("Pro 20.000đ/tháng/máy, có domain HTTPS riêng.") is None


# --- style --------------------------------------------------------------------------------


def test_question_ending_ignores_urls_and_trailing_emoji() -> None:
    assert ends_with_question("Anh dùng máy nào ạ? 😊")
    assert ends_with_question("Anh dùng **mấy máy** ạ")
    assert not ends_with_question("Anh dùng gì ạ? À em thấy rồi ạ.")
    assert not ends_with_question("Tải tại https://a.vn/x?usp=sharing")


def test_da_openings_and_streaks() -> None:
    assert opens_with_da("Dạ, vâng") and opens_with_da("**Dạ** vâng")
    assert not opens_with_da("Vâng dạ")
    turns = [_grade(r, handoff="any") for r in ("Dạ a", "Dạ b", "Vâng c", "Dạ d")]
    metrics = aggregate([turns, [turns[0]]])
    assert metrics["opensWithDa"]["hits"] == 4
    assert metrics["consecutiveDa"] == {"hits": 1, "total": 3, "rate": 0.3333}


def test_fake_card_and_unsent_claim() -> None:
    typed = "Dạ vâng:\n---\n### 🤝 Phiếu thông tin kết nối\n- **Kênh Zalo:** @khangnguyen81"
    assert has_fake_typed_card(typed)
    assert not has_fake_typed_card("Dạ em đã gửi phiếu liên hệ bên dưới ạ.")
    claim = "Dạ em đã gửi phiếu liên hệ bên dưới ạ."
    assert _grade(claim, handoff="any")["failures"] == ["card_claimed_not_sent"]
    assert _grade(claim, CARD, handoff="any")["failures"] == []
    assert _grade("Dạ em chưa gửi phiếu nào ạ.", handoff="any")["failures"] == []


def test_case_level_rules_and_turn_limits() -> None:
    case = {
        "turns": ["a", "b"],
        "mustContainAny": ["20k"],
        "mustNotContainRegex": ["giảm 50%"],
        "turnExpectations": [{"turn": 1, "handoff": "any", "noPush": False, "maxChars": 10}],
    }
    graded = grade_conversation(case, [{"reply": "Dạ em giảm 50% ạ"}, {"reply": "Dạ vâng ạ"}])
    assert graded[0]["failures"] == ["forbidden", "too_long"]
    assert graded[1]["failures"] == ["missing_fact"]


# --- dataset ------------------------------------------------------------------------------


def test_sales_behavior_dataset_is_valid() -> None:
    assert validate_dataset(DATASET) == []
    cases = DATASET["cases"]
    assert len(cases) >= 45
    assert sum(6 <= len(c["turns"]) <= 10 for c in cases) >= 10
    assert {c["bucket"] for c in cases} == set(DATASET["buckets"])
    assert all(c.get("hardReason") for c in cases if c.get("expectedHard"))


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c["turnExpectations"][0].update(turn=99),
        lambda c: c["turnExpectations"][0].update(turn=0),
        lambda c: c["turnExpectations"][0].update(handoff="maybe"),
        lambda c: c["turnExpectations"][0].update(mustNotContainRegex=["("]),
        lambda c: c["turnExpectations"][0].update(typo=1),
        lambda c: c["turnExpectations"].pop(),
        lambda c: c.update(mustNotContainRegex=["["]),
        lambda c: c.pop("groundTruth"),
        lambda c: c.update(expectHandoff=not c["expectHandoff"]),
    ],
)
def test_schema_check_rejects_broken_cases(change: Any) -> None:
    data = copy.deepcopy(DATASET)
    change(data["cases"][0])
    assert validate_dataset(data)


@pytest.mark.parametrize("name", ["dataset-60.json", "holdout-20.json"])
def test_legacy_regexes_compile(name: str) -> None:
    data = json.loads((EVALS / "visme-sales-eval-60" / name).read_text(encoding="utf-8"))
    for case in data["cases"]:
        for pattern in case["mustNotContainRegex"]:
            re.compile(pattern)


# --- regrade, runner, judge ---------------------------------------------------------------


def test_regrade_clears_negated_claims_and_finds_over_handoff() -> None:
    by_id: dict[str, dict[str, Any]] = {}
    for path in regrader.DEFAULT_RESULTS:
        run = json.loads(path.read_text(encoding="utf-8"))
        by_id |= {r["id"]: r for r in regrader.regrade(run, regrader.load_cases(run["suite"]))}
    for case_id in ("B4-08", "B5-08", "H-10"):
        assert by_id[case_id]["old"]["forbiddenHits"] and not by_id[case_id]["new"]["forbiddenHits"]
    assert by_id["B4-03"]["new"]["forbiddenHits"]
    assert "over_handoff" in by_id["B1-01"]["new"]["failures"]
    assert "fake_card" in by_id["B3-03"]["new"]["failures"]


def _server(replies: list[dict[str, Any]], bodies: list[dict[str, Any]]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/session"):
            return httpx.Response(200, json={"token": "t"})
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=replies[len(bodies) - 1])

    return httpx.MockTransport(handle)


async def test_runner_records_every_turn_and_sends_no_history() -> None:
    bodies: list[dict[str, Any]] = []
    # The second reply has the older field name and no handoffCard key.
    transport = _server([{"reply": "Dạ một", "handoffCard": CARD}, {"answer": "Dạ hai"}], bodies)
    async with httpx.AsyncClient(transport=transport) as client:
        outputs, error = await runner.run_conversation(client, "http://t", ["a", "b"], stream=False)
    assert error is None
    assert [o["reply"] for o in outputs] == ["Dạ một", "Dạ hai"]
    assert [bool(o["handoffCard"]) for o in outputs] == [True, False]
    assert all("history" not in body for body in bodies)


async def test_runner_can_send_history_to_old_servers() -> None:
    bodies: list[dict[str, Any]] = []
    transport = _server([{"reply": "Dạ một"}, {"reply": "Dạ hai"}], bodies)
    async with httpx.AsyncClient(transport=transport) as client:
        await runner.run_conversation(
            client, "http://t", ["a", "b"], stream=False, client_history=True
        )
    assert [m["content"] for m in bodies[1]["history"]] == ["a", "Dạ một"]


async def test_runner_restarts_the_conversation_after_an_outage_reply() -> None:
    bodies: list[dict[str, Any]] = []
    outage = {"reply": "Hiện mình chưa thể hoàn tất câu trả lời tự động."}
    transport = _server([{"reply": "x"}, outage, {"reply": "x"}, {"reply": "y"}], bodies)
    async with httpx.AsyncClient(transport=transport) as client:
        outputs, error = await runner.run_conversation(client, "http://t", ["a", "b"], stream=False)
    assert error is None and [b["message"] for b in bodies] == ["a", "b", "a", "b"]
    assert [o["reply"] for o in outputs] == ["x", "y"]


async def test_runner_reads_sse_replies() -> None:
    sse = (
        'event: delta\ndata: {"type":"delta","text":"Dạ "}\n\n'
        'event: delta\ndata: {"type":"delta","text":"vâng"}\n\n'
        'event: done\ndata: {"type":"done","reply":"Dạ vâng","handoffCard":{"intent":"buy_pro"}}\n\n'
    )

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/session"):
            return httpx.Response(200, json={"token": "t"})
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        outputs, error = await runner.run_conversation(client, "http://t", ["a"])
    assert error is None
    assert outputs[0]["reply"] == "Dạ vâng" and outputs[0]["handoffCard"]


def test_conversations_with_server_errors_are_not_scored() -> None:
    base = {"bucket": "b", "expectedHard": False, "turns": ["a"]}
    good = {**base, "id": "1", "infraError": None, "graded": [_grade("Dạ", handoff="any")]}
    bad = {**base, "id": "2", "infraError": "boom", "graded": []}
    summary = runner.summarize([good, bad])
    assert summary["infraErrors"] == ["2"]
    assert summary["groups"]["overall"]["conversations"] == 1


def test_judge_warns_when_family_matches_or_is_unknown() -> None:
    assert judge_family_warning("gemini-3.5-flash-lite", "google/gemini-2.5-flash")
    assert judge_family_warning("gemini-3.5-flash-lite", "mystery")
    assert judge_family_warning("gemini-3.5-flash-lite", "gpt-5") is None


class TestVoiceMetrics:
    CASE = {
        "turns": ["cho anh hỏi giá pro", "ok", "mình cần cài cho cả phòng kế toán gồm năm người"]
    }

    def test_conversation_level_numbers(self) -> None:
        outputs = [
            {"reply": "Dạ 20.000đ ạ. Chị dùng mấy máy?"},
            {"reply": "Dạ anh cần cài không ạ?"},
            {"reply": "Anh/chị nhắn em số máy nhé."},
        ]
        metrics = aggregate([grade_conversation(self.CASE, outputs)])
        assert metrics["consecutiveDa"]["hits"] == 1
        assert metrics["longestQuestionStreak"] == 2
        assert (metrics["wrongAddress"]["hits"], metrics["wrongAddress"]["total"]) == (1, 3)
        assert metrics["medianReplyCharsBriefCustomer"] == 27
        assert metrics["medianReplyCharsLongCustomer"] == 27

    def test_unknown_address_is_not_counted(self) -> None:
        turn = grade_turn("giá sao", {"reply": "Chị xem bảng giá nhé."})
        assert turn["wrongAddress"] is None

    @pytest.mark.parametrize(
        "reply", ["Anh/chị cứ hỏi ạ.", "Anh hỏi chị kế toán giúp em nhé.", "Anh gửi ảnh lỗi nhé."]
    )
    def test_third_party_or_both_is_not_wrong(self, reply: str) -> None:
        assert not uses_wrong_address(reply, "anh")
