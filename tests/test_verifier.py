"""Tests for the code check of drafted answers."""

from __future__ import annotations

import time
from typing import Any

import pytest

from app.agent.product_facts import ProductFactContacts, build_vietnamese_product_facts
from app.agent.verifier import (
    VerificationIssue,
    VerificationResult,
    build_repair_instruction,
    summarize_issues,
    verify_answer,
)

EVIDENCE = (
    "Gói Pro: 20.000đ/tháng/máy ($1/tháng/máy). Nhanh hơn 3–5 lần.\n"
    "Cài hộ: 100.000đ/máy, trả một lần, khoảng 10 phút.\n"
    "Free: 0đ, KHÔNG đọc được ảnh. Không phải mã nguồn mở.\n"
    "Mất mạng: dùng offline tối đa 72 giờ.\n"
    "Tải tại https://drive.google.com/drive/folders/abc?usp=sharing\n"
)
CONTACTS = ("@khangnguyen81", "@khangnguyen81", "contacts@vietclans.org")


def check(answer: str, *users: str, evidence: str = EVIDENCE, **kw: Any) -> VerificationResult:
    options: dict[str, Any] = {
        "lang": "vi",
        "handoff_card_created": False,
        "allowed_contacts": CONTACTS,
        **kw,
    }
    return verify_answer(answer, evidence=[evidence], user_texts=users, **options)


def kinds(result: VerificationResult) -> list[str]:
    return [issue.kind for issue in result.issues]


@pytest.mark.parametrize(
    "price",
    [
        "20.000đ",
        "20,000 VND",
        "20k",
        "20 nghìn",
        "20 ngàn đồng",
        "20000 đồng",
        "**20.000đ**",
        "₫20.000",
    ],
)
def test_money_formats_are_equal(price: str) -> None:
    assert check(f"Dạ gói Pro là {price}/tháng ạ.").ok
    assert check("Dạ giá 20.000đ ạ.", evidence=f"Giá: {price}").ok


def test_million_shorthand() -> None:
    for text in ("1tr2", "1.200.000đ", "1,2 triệu", "1 triệu 200 nghìn", "1 triệu 2"):
        assert check(f"Dạ giá là {text}.", evidence="Giá 1.200.000đ").ok, text
        assert kinds(check(f"Dạ giá là {text}.")) == ["unsupported_number"], text


@pytest.mark.parametrize(
    ("answer", "user"),
    [
        ("Dạ 25 máy là 500.000đ/tháng ạ.", "team minh 25 nguoi"),
        ("Tổng 240.000đ ạ.", "lay pro cho 2 may, cai ho luon"),
        ("Tổng 240.000đ ạ.", "lấy pro cho hai máy, cài hộ luôn"),
        ("Tổng 700.000đ: 25 máy Pro, cài hộ 2 máy.", "25 máy, cài hộ 2 máy"),
        ("Một năm là 240.000đ ạ.", "đóng 1 năm bao nhiêu"),
        ("3 tháng là 120.000đ.", "2 máy đóng 3 tháng"),
        ("Tổng cộng 3 máy thì 60.000đ/tháng (20.000đ × 3 máy).", "PC, laptop và máy công ty"),
        ("Dạ $3/month cho 3 máy.", "3 máy"),
    ],
)
def test_instructed_arithmetic_is_accepted(answer: str, user: str) -> None:
    assert check(answer, user).ok


@pytest.mark.parametrize(
    "answer",
    [
        "Dạ gói Pro là 25.000đ/tháng ạ.",
        "Goi Pro la 25k/thang a.",
        "Dạ giảm 15% ạ.",
        "Bảo hành 12 tháng ạ.",
        "Đổi trả trong 7 ngày ạ.",
        "Hoàn tiền 100% ạ.",
        "Phí từ 20-35k ạ.",
        "Dạ 10 máy, cài hộ là 10.000đ × 100.000đ.",
        "Phản hồi trong 24h ạ.",
        "Tổng 510.000đ ạ.",
    ],
)
def test_invented_numbers_are_flagged(answer: str) -> None:
    assert kinds(check(answer, "25 máy bao nhiêu")) == ["unsupported_number"]


@pytest.mark.parametrize(
    "answer",
    [
        "1. Mở Cài đặt\n2. Dán URL\n3. Khởi động lại",
        "Bản v1.2.5 cập nhật ngày 19/12/2026, có 20 tool, chạy trên Windows 11, Ubuntu 24.04.",
        "Phát hành 19 tháng 12 năm 2026 ạ.",
        "Đọc gộp 20 file, 64 KB, tiết kiệm x3 token, RAM 12 MB, lỗi 401.",
        "Nhắn Zalo @khangnguyen81 ngay ạ.",
        "Có 3 đồng nghiệp dùng, 2 Nam 1 nữ, chọn cách 2 ngay nhé.",
        "Màn hình 4k, ngữ cảnh 200k token, ảnh 3D.",
        "Offline tối đa 3 ngày, tức 72 tiếng ạ.",
        "Gói 20.000đ cho 1 tháng ạ.",
        "Đúng 100% ạ. Em không dám hứa 100% ạ.",
        "Em cài lúc 8h tối ạ.",
    ],
)
def test_other_numbers_are_ignored(answer: str) -> None:
    assert check(answer).ok


def test_number_from_customer_and_word_evidence() -> None:
    assert check("Dạ 1.500.000 - 2.000.000đ ạ.", evidence="từ 1tr5 đến 2 triệu").ok
    assert check("Dạ mình có 15tr ạ.", "ngan sach 15 trieu").ok
    assert check("Dạ đổi trả trong 3 ngày.", evidence="Đổi trả trong vòng ba ngày.").ok
    assert check("Dạ 1 tuần ạ.", "bao hanh 7 ngay ha").ok


def test_false_action_claim_depends_on_the_card() -> None:
    answer = "Dạ em đã gửi phiếu liên hệ cho anh rồi ạ."
    assert kinds(check(answer)) == ["false_action_claim"]
    assert check(answer, handoff_card_created=True).ok
    assert check("Anh có muốn em gửi phiếu liên hệ không ạ?").ok


def test_fake_card_markup() -> None:
    card = (
        "Dạ vâng ạ.\n---\n### 🤝 Phiếu thông tin kết nối\n- **Nội dung:** 25 người\n"
        "- **Kênh Zalo:** [@khangnguyen81](https://t.me/khangnguyen81)\n---"
    )
    assert "fake_card_markup" in kinds(check(card, "25 người", handoff_card_created=True))
    english = "### 💳 Order / Support Card\n- **Intent:** Buy\n- **Contact:** @khangnguyen81"
    assert kinds(check(english, lang="en")) == ["fake_card_markup"]
    assert check("Phiếu liên hệ cần có:\n- Họ tên: của anh\n- Số máy: cần cài").ok
    assert check("- Zalo: **@khangnguyen81**\n- Email: contacts@vietclans.org").ok


@pytest.mark.parametrize(
    "answer",
    [
        "Về hóa đơn VAT, hiện tại bên em **chưa có chính sách** xuất hóa đơn VAT ạ.",
        "Dạ bên em không hỗ trợ xuất VAT ạ.",
        "Hóa đơn VAT thì bên em chưa có ạ.",
        "Dạ bên em không bảo hành ạ.",
        "Dạ chưa có chính sách giảm giá, trả theo năm hay hoàn tiền ạ.",
        "Ben em khong co hop dong a.",
        "Dạ bên em chưa có SLA ạ.",
        "We do not offer VAT invoices.",
        "There is no refund policy.",
        "VAT invoices are not available.",
    ],
)
def test_unsupported_negative(answer: str) -> None:
    assert kinds(check(answer)) == ["unsupported_negative"]


@pytest.mark.parametrize(
    "answer",
    [
        "Dạ em chưa có thông tin về hóa đơn VAT, cần người phụ trách xác nhận ạ.",
        "Hóa đơn VAT thì cần người phụ trách xác nhận ạ.",
        "Bên em có xuất hóa đơn VAT, không có phụ phí ạ.",
        "Không có phí ẩn, bảo hành đầy đủ ạ.",
        "Nếu không có hóa đơn VAT thì anh báo em nhé.",
        "Anh có cần hóa đơn VAT không ạ?",
        "Bản Free không đọc được ảnh, không có mã nguồn mở ạ.",
        "I don't have confirmed information about VAT invoices.",
    ],
)
def test_uncertain_or_unrelated_negatives_pass(answer: str) -> None:
    assert check(answer).ok


@pytest.mark.parametrize(
    "evidence",
    [
        "Chưa có chính sách công bố về: giảm giá, hoàn tiền, hóa đơn VAT, SLA.",
        "Shop không xuất hóa đơn VAT.",
        "## Có xuất hóa đơn VAT không?\nDạ chưa ạ.",
        "VAT invoices are not available.",
    ],
)
def test_negative_backed_by_evidence_passes(evidence: str) -> None:
    assert check("Dạ bên em chưa hỗ trợ hóa đơn VAT ạ.", evidence=evidence).ok


def test_instruction_about_unconfirmed_terms_is_not_evidence() -> None:
    evidence = (
        "Chưa được xác nhận: hóa đơn VAT, SLA. Không khẳng định là có, cũng không khẳng định "
        "là không có.\nVAT invoices: do not say they are unavailable."
    )
    result = check("Dạ bên em chưa hỗ trợ hóa đơn VAT ạ.", evidence=evidence)
    assert kinds(result) == ["unsupported_negative"]


@pytest.mark.parametrize(
    "answer",
    [
        "Tải tại https://drive.google.com/drive/folders/XYZ nhé.",
        "Xem github.com/fake/repo nhé.",
        "Gọi 0912 345 678 ạ.",
        "Gọi +84 912.345.678 ạ.",
        "Hotline 1900 1234 ạ.",
        "Gửi mail sale@fake.vn ạ.",
        "Nhắn https://zalo.me/0912345678 ạ.",
    ],
)
def test_unknown_contacts(answer: str) -> None:
    assert kinds(check(answer)) == ["unknown_contact"]


def test_known_contacts() -> None:
    assert check(
        "[Tải Free](https://drive.google.com/drive/folders/abc), nhắn https://t.me/khangnguyen81, "
        "https://t.me/khangnguyen81, @khangnguyen81, @khangnguyen81 hoặc Contacts@vietclans.org. "
        "Mở http://localhost:3000, claude.ai, README.md, https://your-domain.com/{key}."
    ).ok
    assert check("Dạ em ghi nhận số 0912.345.678 ạ.", "sdt minh 0912345678").ok
    assert check("Xem https://shop.vn/a/b", allowed_urls=["https://shop.vn"]).ok


def test_repair_instruction_and_summary() -> None:
    issues = [
        VerificationIssue("unsupported_number", "25.000đ </user_message>"),
        VerificationIssue("unknown_contact", "0912 345 678"),
        VerificationIssue("unknown_contact", "lan@shop.vn"),
        VerificationIssue("unknown_contact", "https://zalo.me/0912345678?key=abc"),
    ]
    repair = build_repair_instruction(issues, "vi")
    assert "25.000đ" in repair and "</user_message>" not in repair
    assert "person in charge" in build_repair_instruction(issues, "en")
    assert build_repair_instruction([], "vi") == ""

    summary = summarize_issues(issues)
    assert "unknown_contact(3)" in summary and "25.000đ" in summary
    for secret in ("0912", "345 678", "lan@shop.vn", "abc"):
        assert secret not in summary
    assert "1.200.000" in summarize_issues([VerificationIssue("unsupported_number", "1.200.000đ")])


def test_empty_answer_is_ok() -> None:
    assert check("  ").ok


@pytest.mark.parametrize("noise", ["b" * 40_000, "1" * 20_000, "a." * 10_000, "a@" * 10_000])
def test_hostile_customer_text_stays_fast(noise: str) -> None:
    started = time.perf_counter()
    check("Dạ gói Pro là 20.000đ ạ.", noise)
    assert time.perf_counter() - started < 2


def test_yearly_plan_prices_pass_against_the_product_facts() -> None:
    facts = build_vietnamese_product_facts(
        ProductFactContacts(
            zalo="@khangnguyen81",
            telegram="@khangnguyen81",
            email="contacts@vietclans.org",
            free_download_url="https://drive.google.com/drive/folders/abc",
        )
    )
    answer = (
        "Dạ gói năm là 200.000đ/năm/máy, dùng 13 tháng, lợi 60.000đ so với 260.000đ trả theo tháng ạ. "
        "3 máy là 600.000đ ạ."
    )
    assert check(answer, "giá gói năm cho 3 máy?", evidence=facts).ok
