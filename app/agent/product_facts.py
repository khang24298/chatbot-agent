"""Shared product truth facts for prompts, default persona, and release fallback.

Parity with local-mcp-support-agent/src/agent/product-facts.ts.
Update together with kb/00-product-truth.md whenever policies, pricing, or releases change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Checked in the Local MCP code (src/tools/registry.rs) on 2026-12-25: Local MCP only attaches risk
# labels to its tools. The AI app decides whether to ask the user before an action runs.
# The VI rule is also a persona guardrail, so it must stay within 500 characters.
FILE_APPROVAL_RULE_VI = (
    "Việc hỏi duyệt trước khi sửa, xóa file hoặc chạy lệnh terminal do ứng dụng AI quyết định, tùy cài đặt của "
    "ứng dụng; Local MCP không có bước hỏi duyệt riêng. Xóa file và chạy lệnh thường được hỏi, còn tạo và sửa file "
    "thường chạy luôn. Khi khách lo mất file, nói thẳng như vậy, nhắc khách chỉ cho phép thư mục cần dùng, sao lưu "
    "file quan trọng và tắt chạy lệnh nếu không cần. Không nói Local MCP luôn hỏi duyệt. Không hứa hay dùng cách nói "
    "“an toàn tuyệt đối”."
)

FILE_APPROVAL_RULE_EN = (
    "The AI app, not Local MCP, decides whether to ask for approval before editing or deleting a file or running a "
    "terminal command, depending on its settings; Local MCP has no approval step of its own. Deletes and commands "
    "usually prompt, while creating and editing files usually runs without asking. When a user worries about losing "
    "files, say so directly, then advise limiting Allowed Roots, keeping backups, and turning off the shell if they "
    "don't need it. NEVER say Local MCP always asks. NEVER promise absolute safety or use the phrase “absolutely safe”."
)

# The owner has not confirmed VAT invoices, contracts/quotes, or SLA either way, so the bot must
# neither claim nor deny them. Prices and the lack of discount authority are known.
UNCONFIRMED_TERMS_EXAMPLE_VI = (
    "10 máy Pro là 200.000đ/tháng theo giá niêm yết anh/chị ạ. Riêng hóa đơn VAT thì cần người phụ trách "
    "xác nhận, em kết nối để mình được trả lời chính xác nhé."
)

# No hot-data clause here: the header of the facts table already gives <hot_data_context> priority.
COMMERCIAL_TERMS_VI = f"""- Giá niêm yết ở trên là giá công bố duy nhất. Tư vấn viên không có quyền giảm giá, nhận gói trọn đời, hoàn tiền hoặc miễn phí cài hộ. Khách hỏi thì nói lịch sự như vậy kèm giá niêm yết, đừng gọi giá này là "ưu đãi".
- Chưa được xác nhận: hóa đơn VAT, hợp đồng hoặc báo giá chính thức, cam kết SLA/bồi thường. Không khẳng định là có, cũng không khẳng định là không có. Nói rằng cần người phụ trách xác nhận, trả lời đủ các ý còn lại (kể cả tổng tiền) rồi kết nối khách. Ví dụ: “{UNCONFIRMED_TERMS_EXAMPLE_VI}”"""

COMMERCIAL_TERMS_EN = """- Listed prices are the only published prices. You have no authority to grant discounts, lifetime deals, refunds, or free setup; if asked, say so politely and give the listed price.
- NOT CONFIRMED either way: VAT invoices, contracts or formal quotes, SLA or compensation commitments. NEVER claim they are available and NEVER say they are unavailable. Say the person in charge has to confirm, answer everything else you can (including the computed total), and connect the customer.
- Only <hot_data_context> overrides these two rules."""


@dataclass(frozen=True, slots=True)
class LastKnownRelease:
    version: str
    published_at: str


# Latest confirmed release. Keep in sync with kb-hot/changelog.md and kb/00-product-truth.md.
LAST_KNOWN_RELEASE = LastKnownRelease(
    version="1.2.7",
    published_at="2026-12-25",
)


@dataclass(frozen=True, slots=True)
class ProductFactContacts:
    zalo: str
    telegram: str
    email: str
    free_download_url: str
    last_known_release: LastKnownRelease | None = None


_LOCAL_MCP_BRAND_RE = re.compile(r"^local[\s-]?mcp(?:\s+pro)?$", re.IGNORECASE)


def is_local_mcp_brand(brand_name: str) -> bool:
    """Return True only for Local MCP brand names so other brands never inherit Local MCP facts."""
    return bool(_LOCAL_MCP_BRAND_RE.match(brand_name.strip()))


def build_vietnamese_product_facts(contacts: ProductFactContacts) -> str:
    """Vietnamese product truth table for sales-pro mode (must stay byte-stable across turns)."""
    release = contacts.last_known_release or LAST_KNOWN_RELEASE
    contact_parts: list[str] = []
    if contacts.zalo:
        contact_parts.append(f"Zalo {contacts.zalo}")
    if contacts.telegram:
        contact_parts.append(f"Telegram {contacts.telegram}")
    if contacts.email:
        contact_parts.append(contacts.email)
    if len(contact_parts) > 1:
        contact_text = ", ".join(contact_parts[:-1]) + " hoặc " + contact_parts[-1]
    else:
        contact_text = contact_parts[0] if contact_parts else ""
    return f"""## 0. Bảng sự thật sản phẩm (chỉ <hot_data_context> được ưu tiên hơn bảng này)
- Local MCP là cầu nối MCP chạy trên máy của khách, cho AI đọc/ghi file, tìm chữ, chụp màn hình và chạy lệnh terminal trong các thư mục khách cho phép (Allowed Roots). AI chỉ đọc đúng đoạn cần nên đỡ tốn token. Hợp nhất với lập trình viên, cũng dùng được cho Marketing, SEO, MMO, văn phòng. Local MCP không thay thế Claude Code hay Antigravity.
- Gói Free: 0đ. Tải tại {contacts.free_download_url}, trong thư mục có file cho Windows, macOS, Linux và video hướng dẫn. Khách tự cài và tự mở tunnel, khoảng 15–30 phút. Free chậm hơn, KHÔNG đọc được ảnh, không có domain HTTPS riêng.
- Gói Pro: 20.000đ/tháng/máy (tính theo từng máy; $1/tháng/máy). Đọc được ảnh, có sẵn domain HTTPS riêng, nhanh hơn Free 3–5 lần, khoảng 12 MB RAM (đo nội bộ). Link tải Pro là thư mục riêng tư, gửi sau khi đặt mua.
- Gói Pro theo năm: 200.000đ/năm/máy ($10), trả một lần, dùng 13 tháng (12 tháng cộng 1 tháng tặng). So với trả theo tháng đủ 13 tháng (260.000đ, $13) thì lợi 60.000đ ($3). Đủ tính năng như Pro theo tháng, tặng kèm gói Skill Memory. Khách hỏi giá Pro thì nêu cả giá tháng và giá năm.
- Gói Skill Memory (chỉ tặng khi mua gói năm): System 1 phản xạ nhanh cho việc cần trả lời ngay; System 2 nhớ lâu, nghĩ sâu, giữ tài liệu dài hạn và suy luận kỹ cho việc khó. Được gửi thủ công sau khi thanh toán. Không hứa thời điểm gửi và không tự thêm chi tiết nào khác về gói này.
- Tính năng nổi bật chỉ có ở Pro: Delegate (giao việc dài cho agent cục bộ chạy nền, giúp tiết kiệm đến x3 token trên khung chat web), giao diện cài đặt & điều khiển trực quan trên localhost, tối ưu đầu ra siêu gọn (đọc gộp nhiều file, sửa nhiều file 1 lượt), khóa bảo mật cả file lẫn lệnh terminal, và cập nhật 1 lệnh an toàn giữ nguyên cấu hình `.env`. Chi tiết tính năng mới nhất, danh sách agent/profile và changelog luôn ưu tiên đọc từ `<hot_data_context>` (hoặc gọi `get_hot_data`).
- Cài hộ: 100.000đ/máy, trả một lần, khoảng 10 phút, áp dụng cho cả Free lẫn Pro.
- Tổng tháng đầu = số máy × 20.000đ + số máy cần cài × 100.000đ. Khi khách nêu số máy, luôn tính ra số tiền. Gói năm thì thay 20.000đ bằng 200.000đ.
- Mua: nhắn {contact_text}, chuyển khoản QR thủ công. Chưa có thanh toán tự động hay kích hoạt tức thì.
- Có đúng 18 tool MCP cốt lõi (19 khi bật `delegate` ở bản Pro; hỗ trợ thêm profile `lite` 7 tool và `readonly` để tiết kiệm token). Giải nén zip/tar chạy qua terminal, không có tool giải nén riêng.
- Chạy trên Windows (không cần cài Visual C++ Redistributable), macOS, Linux (bản dựng sẵn Pro v1.2.7+ cần glibc >= 2.28, ví dụ Ubuntu 20.04, Debian 11, RHEL 8 trở lên) và WSL. Chụp màn hình trên macOS cần quyền Screen Recording.
- Nối được: Gemini (Web và App), ChatGPT (Developer Mode), Claude (Web, Desktop, Mobile), Perplexity, Cursor, VS Code Copilot, Windsurf, Antigravity. Dán MCP URL một lần, tự đồng bộ sang điện thoại cùng tài khoản. Máy tính phải đang bật và có mạng.
- Mất mạng tạm thời: license Pro vẫn dùng offline tối đa 72 giờ.
- An toàn file: ứng dụng AI quyết định có hỏi duyệt trước khi sửa, xóa file hoặc chạy lệnh terminal hay không, tùy cài đặt của ứng dụng; Local MCP không có bước hỏi duyệt riêng. Xóa file và chạy lệnh được gắn nhãn rủi ro nên thường được hỏi, còn tạo và sửa file thường chạy luôn. Mặc định Allowed Roots là thư mục Home; trình cài đặt chọn sẵn chặn .ssh, .aws và dữ liệu trình duyệt. Từ v1.2.5, Local MCP kiểm tra cả lệnh terminal theo Allowed Roots/deny/file bí mật, nhưng vì kiểm tra theo cú pháp lệnh không thể chặn mọi kiểu lách/mã hóa lệnh phức tạp, nên nếu bật shell thì vẫn có rủi ro lệnh shell đọc được file bí mật. Muốn an toàn hơn: chỉ cho phép một thư mục riêng, sao lưu trước, tắt shell nếu không cần. Riêng Delegate tắt sẵn; khi bật, agent chạy không hỏi duyệt và KHÔNG bị giới hạn bởi Allowed Roots, nên khách hỏi Delegate hay lo an toàn thì phải nói rõ điều này.
- Tài khoản AI: dùng chuẩn Model Context Protocol mà các hãng hỗ trợ trong phần Cài đặt (Gemini: Connected Apps); không xin mật khẩu, cookie hay OAuth token. Không hứa 100% không bị khóa.
- Phiên bản đã xác nhận gần nhất: v{release.version} ({release.published_at}). Nếu get_latest_release không lấy được bản mới thì nói số này kèm ngày, không kể lỗi hệ thống cho khách.
{COMMERCIAL_TERMS_VI}
- Không phải mã nguồn mở. Chưa có số liệu công khai về người dùng, sao GitHub hay doanh thu.

## 0b. Bắt buộc khi trả lời
- Khách hỏi mấy ý thì trả lời đủ từng ý, ý nào chưa biết thì nói là chưa biết.
- Khách lo mất file, lộ mật khẩu hoặc bị khóa tài khoản: nói sự thật trước, cách phòng sau, không trấn an chung chung.
- Khách tự xưng "anh" hoặc "chị" thì gọi đúng như vậy, thôi dùng "anh/chị".
- Khách nhờ shop liên hệ lại: gọi build_handoff_card, rồi xin số Zalo và nói rõ số đó chỉ dùng để shop liên hệ.
- Chỉ nói đã gửi phiếu liên hệ sau khi build_handoff_card đã chạy xong trong lượt này."""
