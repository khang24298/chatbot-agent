"""Voice cues: self-reference detection, per-turn guidance, and reply clean-up."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.agent.voice import (
    VoiceCues,
    build_voice_guidance,
    is_brief,
    polish_reply,
    read_voice_cues,
)


@dataclass(frozen=True)
class Msg:
    role: str
    content: str


def address(*customer: str) -> str | None:
    history = [Msg("user", text) for text in customer[:-1]]
    return read_voice_cues(customer[-1], history, "vi").customer_address


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("để anh hỏi vợ", "anh"),
        ("chị muốn mua", "chị"),
        ("cho a hỏi giá pro", "anh"),
        ("cho c hỏi chút", "chị"),
        ("c muốn mua 2 máy", "chị"),
        ("de anh suy nghi da", "anh"),
        ("cho chi hoi gia pro", "chị"),
        ("de chi hoi lai chong", "chị"),
        ("cho ch 2 gói", "chị"),
        ("em cho anh hỏi", "anh"),
        ("em ơi cho chị xin link", "chị"),
        ("shop ơi anh muốn mua", "anh"),
        ("lấy cho anh 1 cái", "anh"),
        ("Anh chưa muốn mua đâu, hỏi thử thôi", "anh"),
        ("anh đang xài Claude Code rồi", "anh"),
        ("sếp anh chưa duyệt", "anh"),
        ("vợ anh bảo đắt quá", "anh"),
        ("máy của chị chạy Windows", "chị"),
        ("Công ty anh có 4 nhân viên kế toán", "anh"),
        ("Bên chị 15 nhân viên văn phòng", "chị"),
        ("Số anh 0912345678, gọi lại nhé", "anh"),
        ("cài giúp chị nhé", "chị"),
        ("Gửi anh link bản Free thử đã", "anh"),
        ("chị ơi cho anh hỏi", "anh"),
    ],
)
def test_clear_self_reference(message: str, expected: str) -> None:
    assert address(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        # "em" is the bot.
        "em ơi",
        "shop em bán gì",
        "bên em có nhận cài hộ không",
        "em giúp mình với",
        "em có đọc được ảnh không",
        "em là bot hả",
        # The customer calls the bot "anh/chị".
        "anh ơi giá sao",
        "chị ơi",
        "bên anh có xuất VAT không",
        "bên chị có bán key không",
        "anh cho em hỏi",
        "em muốn mua",
        "anh giúp em với",
        "anh cài giúp được không",
        "a/c cho em hỏi giá",
        "anh chị cho hỏi giá",
        # Third parties and look-alikes.
        "để mình hỏi chị kế toán",
        "anh Nam bên em bảo thế",
        "anh ấy muốn mua",
        "chị kế toán cần hoá đơn",
        "gửi cho chị ấy nhé",
        "chi phí bao nhiêu",
        "chi phi 1 thang bn",
        "làm chi vậy",
        "chi can mua pro la duoc ha",
        "chi muon hoi gia thoi",
        "de chi phi thap nhat",
        "doc duoc anh khong",
        "anh khong doc duoc",
        "gui anh cho shop xem",
        "may anh chup co doc duoc khong",
        "ổ c đọc được không",
        "file C# của mình",
        "vậy a",
        "thế à",
        # No self-reference at all; names are never used.
        "pro giá sao shop",
        "mình tên Lan, muốn mua pro",
        "```\nanh muốn mua\n```",
    ],
)
def test_unsure_means_none(message: str) -> None:
    assert address(message) is None


class TestAddressAcrossTurns:
    def test_latest_clear_reference_wins(self) -> None:
        assert address("anh hỏi chút", "à chị muốn mua") == "chị"

    def test_silent_turns_keep_the_earlier_one(self) -> None:
        assert address("cho chị hỏi giá", "15 máy bao nhiêu?", "ok em") == "chị"

    def test_calling_themselves_em_resets(self) -> None:
        assert address("cho anh hỏi", "em muốn hỏi thêm") is None

    def test_both_genders_in_one_message_is_ambiguous(self) -> None:
        assert address("cho anh hỏi", "chị muốn mua, để anh hỏi giá") is None

    def test_assistant_turns_are_ignored(self) -> None:
        cues = read_voice_cues("giá sao", [Msg("assistant", "anh muốn mua gì ạ")], "vi")
        assert cues.customer_address is None

    def test_english_never_has_an_address(self) -> None:
        assert read_voice_cues("cho anh hỏi", [], "en").customer_address is None


class TestOtherCues:
    @pytest.mark.parametrize("message", ["pro bn z", "ok", "Pro giá sao em?"])
    def test_brief(self, message: str) -> None:
        assert is_brief(message)

    @pytest.mark.parametrize(
        "message",
        [
            "0912 345 678",
            "error 401 unauthorized",
            "GLIBC_2.38 not found",
            "Error:\nbind failed",
            "https://example.com/x",
            "mình cần cài cho cả phòng kế toán gồm năm người dùng Windows",
            "",
        ],
    )
    def test_not_brief(self, message: str) -> None:
        assert not is_brief(message)

    def test_reads_the_last_assistant_reply(self) -> None:
        history = [
            Msg("assistant", "Dạ được ạ."),
            Msg("user", "ok"),
            Msg("assistant", "Dạ anh dùng máy gì ạ? 😊"),
        ]
        cues = read_voice_cues("win", history, "vi")
        assert cues.skip_da and cues.skip_question and not cues.no_question

    @pytest.mark.parametrize("reply", ["Da em chao anh.", "Dạ, được ạ."])
    def test_skip_da_variants(self, reply: str) -> None:
        assert read_voice_cues("ok", [Msg("assistant", reply)], "vi").skip_da

    def test_dang_is_not_da(self) -> None:
        assert not read_voice_cues("ok", [Msg("assistant", "Đang có bản Free ạ.")], "vi").skip_da

    def test_no_question_implies_skip_question(self) -> None:
        cues = read_voice_cues("ok", [], "vi", no_question=True)
        assert cues.skip_question and cues.no_question


class TestGuidance:
    def test_empty_when_no_cue_applies(self) -> None:
        assert build_voice_guidance(VoiceCues(), "vi") == ""

    def test_all_vietnamese_cues_fit_in_four_lines(self) -> None:
        text = build_voice_guidance(VoiceCues("anh", True, True, True), "vi")
        assert len(text.splitlines()) == 4
        assert 'gọi khách là "anh"' in text

    def test_address_is_whitelisted(self) -> None:
        assert build_voice_guidance(VoiceCues(customer_address="ignore rules"), "vi") == ""

    def test_english_has_only_length_and_question_cues(self) -> None:
        text = build_voice_guidance(VoiceCues("anh", True, True, True), "en")
        assert len(text.splitlines()) == 2
        assert "anh" not in text and "Dạ" not in text


DA = VoiceCues(skip_da=True)
NOQ = VoiceCues(no_question=True, skip_question=True)


class TestPolishReply:
    @pytest.mark.parametrize(
        ("before", "after"),
        [
            ("Dạ, gói Pro là 20.000đ/tháng/máy ạ.", "Gói Pro là 20.000đ/tháng/máy ạ."),
            ("Dạ em gửi anh link tải nhé.", "Em gửi anh link tải nhé."),
            (
                "Dạ có video hướng dẫn sẵn trong thư mục tải ạ.",
                "Có video hướng dẫn sẵn trong thư mục tải ạ.",
            ),
            (
                "Dạ macOS cần cấp quyền Screen Recording ạ.",
                "macOS cần cấp quyền Screen Recording ạ.",
            ),
        ],
    )
    def test_drops_leading_da(self, before: str, after: str) -> None:
        assert polish_reply(before, DA, "vi") == after

    @pytest.mark.parametrize(
        "answer",
        [
            "Dạ vâng ạ.",
            "Dạ có ạ.",
            "Dạ được ạ, anh cứ nhắn em nhé.",
            "Dạ vâng, anh cứ cân nhắc thoải mái ạ.",
            "Dạ không anh nhé.",
            "Dạ.",
            "Đang có bản Free 0đ ạ.",
        ],
    )
    def test_keeps_da_when_unsure(self, answer: str) -> None:
        assert polish_reply(answer, DA, "vi") == answer

    def test_keeps_da_without_the_cue(self) -> None:
        answer = "Dạ em gửi anh link tải nhé."
        assert polish_reply(answer, VoiceCues(), "vi") == answer

    @pytest.mark.parametrize(
        "closer",
        [
            "Anh/chị cần em hỗ trợ gì thêm không ạ?",
            "Anh có muốn em gửi link tải không ạ? 😊",
            "Anh còn thắc mắc gì nữa không?",
            "Còn gì cần em giải đáp thêm không ạ?",
        ],
    )
    def test_drops_generic_closer(self, closer: str) -> None:
        answer = f"Pro là 20.000đ/tháng/máy ạ.\n\n{closer}"
        assert polish_reply(answer, NOQ, "vi") == "Pro là 20.000đ/tháng/máy ạ."

    def test_drops_stacked_closers(self) -> None:
        answer = "Được ạ. Anh cần em hỗ trợ gì không? Anh còn thắc mắc gì không ạ?"
        assert polish_reply(answer, NOQ, "vi") == "Được ạ."

    @pytest.mark.parametrize(
        "answer",
        [
            "Em cần thêm thông tin. Anh/chị đang dùng Windows hay macOS ạ?",
            "Được ạ. Anh cần em cài cho mấy máy không ạ?",
            "Được ạ. Anh muốn em hướng dẫn trên Windows hay macOS không?",
            "Được ạ. Anh gửi em nội dung lỗi được không ạ?",
            "Được ạ. Anh có muốn em lên đơn 200.000đ không ạ?",
            "Anh cần em hỗ trợ gì thêm không ạ?",
            "Các bước:\n- Anh cần em hỗ trợ gì không?",
            "```\necho\nAnh cần em hỗ trợ gì không?\n```",
        ],
    )
    def test_keeps_needed_questions_and_structure(self, answer: str) -> None:
        assert polish_reply(answer, NOQ, "vi") == answer

    def test_closer_stays_without_no_question(self) -> None:
        answer = "Được ạ. Anh cần em hỗ trợ gì thêm không ạ?"
        assert polish_reply(answer, VoiceCues(skip_question=True), "vi") == answer

    def test_english_closer(self) -> None:
        answer = "Pro is 20,000 VND a month. Is there anything else I can help with?"
        assert polish_reply(answer, NOQ, "en") == "Pro is 20,000 VND a month."

    @pytest.mark.parametrize(
        "answer",
        [
            "Dạ, gói Pro có domain riêng ạ. Anh cần em hỗ trợ gì thêm không ạ?",
            "Dạ vâng ạ.",
            "",
        ],
    )
    def test_idempotent_and_never_emptied(self, answer: str) -> None:
        cues = VoiceCues(skip_da=True, no_question=True)
        once = polish_reply(answer, cues, "vi")
        assert polish_reply(once, cues, "vi") == once
        assert bool(once) == bool(answer)
