"""Persona Studio Pydantic v2 schemas and presets (parity with src/persona/types.ts)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.contacts import ContactChannel
from app.agent.product_facts import FILE_APPROVAL_RULE_VI
from app.agent.prompt import (
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    OFFICIAL_ZALO_PHONE,
)

AgentMode = Literal["cost-saver", "sales-pro"]
WarmthLevel = Literal[1, 2, 3, 4, 5]
EmojiPolicy = Literal["none", "subtle", "friendly"]


def _strip_str(v: Any) -> Any:
    return v.strip() if isinstance(v, str) else v


def _strip_str_list(v: Any) -> Any:
    if isinstance(v, list):
        return [item.strip() if isinstance(item, str) else item for item in v]
    return v


class GoldenDialogue(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    user: str = Field(..., min_length=1, max_length=600)
    assistant: str = Field(..., min_length=1, max_length=1500)
    note: str | None = Field(default=None, max_length=240)

    @field_validator("user", "assistant", "note", mode="before")
    @classmethod
    def _trim(cls, v: Any) -> Any:
        return _strip_str(v)


class LastKnownReleaseOverride(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    version: str = Field(..., min_length=1, max_length=40)
    published_at: str = Field(..., min_length=1, max_length=40, alias="publishedAt")

    @field_validator("version", "published_at", mode="before")
    @classmethod
    def _trim(cls, v: Any) -> Any:
        return _strip_str(v)


class ViRegister(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    bot_pronoun: str = Field(default="em", min_length=1, max_length=32, alias="botPronoun")
    user_pronoun: str = Field(default="anh/chị", min_length=1, max_length=32, alias="userPronoun")
    warmth_level: WarmthLevel = Field(default=3, alias="warmthLevel")
    use_emoji: EmojiPolicy = Field(default="subtle", alias="useEmoji")
    banned_phrases: list[str] = Field(default_factory=list, max_length=30, alias="bannedPhrases")

    @field_validator("bot_pronoun", "user_pronoun", mode="before")
    @classmethod
    def _trim_pronouns(cls, v: Any) -> Any:
        return _strip_str(v)

    @field_validator("banned_phrases", mode="before")
    @classmethod
    def _trim_banned(cls, v: Any) -> Any:
        return _strip_str_list(v)

    @field_validator("banned_phrases")
    @classmethod
    def _check_banned_items(cls, items: list[str]) -> list[str]:
        for item in items:
            if not item or len(item) > 120:
                raise ValueError("Each banned phrase must be 1–120 characters.")
        return items


class SalesPlaybook(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    discovery_rule: str = Field(..., min_length=1, max_length=600, alias="discoveryRule")
    objection_playbook: str = Field(..., min_length=1, max_length=800, alias="objectionPlaybook")
    closing_style: str = Field(..., min_length=1, max_length=600, alias="closingStyle")
    max_paragraph_lines: int = Field(default=4, ge=1, le=10, alias="maxParagraphLines")

    @field_validator("discovery_rule", "objection_playbook", "closing_style", mode="before")
    @classmethod
    def _trim(cls, v: Any) -> Any:
        return _strip_str(v)


class PersonaContacts(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    zalo_phone: str | None = Field(default=None, max_length=40, alias="zaloPhone")
    telegram_handle: str | None = Field(default=None, max_length=64, alias="telegramHandle")
    support_email: str | None = Field(default=None, max_length=120, alias="supportEmail")
    hotline: str | None = Field(default=None, max_length=40)
    # Where customers are sent first; None: Zalo for Vietnamese, Telegram for English.
    primary_contact: ContactChannel | None = Field(default=None, alias="primaryContact")
    handoff_templates_vi: dict[str, str] | None = Field(default=None, alias="handoffTemplatesVi")
    handoff_templates_en: dict[str, str] | None = Field(default=None, alias="handoffTemplatesEn")

    @field_validator("zalo_phone", "telegram_handle", "support_email", "hotline", mode="before")
    @classmethod
    def _trim(cls, v: Any) -> Any:
        return _strip_str(v)

    @field_validator("handoff_templates_vi", "handoff_templates_en")
    @classmethod
    def _check_templates(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is None:
            return None
        for key, val in v.items():
            if len(val) > 400:
                raise ValueError(f"Handoff template for '{key}' exceeds 400 characters.")
        return v


class AgentPersonaInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: AgentMode = "cost-saver"
    brand_name: str = Field(default="Local MCP", min_length=1, max_length=120, alias="brandName")
    business_context: str = Field(..., min_length=1, max_length=2000, alias="businessContext")
    vi_register: ViRegister = Field(..., alias="viRegister")
    sales_playbook: SalesPlaybook = Field(..., alias="salesPlaybook")
    contacts: PersonaContacts = Field(default_factory=PersonaContacts)
    golden_dialogues_vi: list[GoldenDialogue] = Field(
        default_factory=list, max_length=8, alias="goldenDialoguesVi"
    )
    golden_dialogues_en: list[GoldenDialogue] = Field(
        default_factory=list, max_length=8, alias="goldenDialoguesEn"
    )
    strict_guardrails: list[str] = Field(
        default_factory=list, max_length=25, alias="strictGuardrails"
    )
    # Optional admin-editable Vietnamese product facts override (replaces built-in table when non-empty).
    product_facts_vi: str | None = Field(default=None, max_length=8000, alias="productFactsVi")
    # Optional admin-editable English product facts block injected into sales-pro EN prefix.
    product_facts_en: str | None = Field(default=None, max_length=8000, alias="productFactsEn")
    # Optional admin-editable fallback release version/date used when update manifest is unavailable.
    last_known_release: LastKnownReleaseOverride | None = Field(
        default=None, alias="lastKnownRelease"
    )

    @field_validator(
        "brand_name", "business_context", "product_facts_vi", "product_facts_en", mode="before"
    )
    @classmethod
    def _trim_strings(cls, v: Any) -> Any:
        return _strip_str(v)

    @field_validator("strict_guardrails", mode="before")
    @classmethod
    def _trim_guardrails(cls, v: Any) -> Any:
        return _strip_str_list(v)

    @field_validator("strict_guardrails")
    @classmethod
    def _check_guardrails(cls, items: list[str]) -> list[str]:
        for item in items:
            if not item or len(item) > 500:
                raise ValueError("Each guardrail must be 1–500 characters.")
        return items

    def to_api_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, exclude_none=True)


class AgentPersonaConfig(AgentPersonaInput):
    version: str = Field(..., min_length=1)


DEFAULT_LOCAL_MCP_PERSONA_INPUT = AgentPersonaInput(
    mode="cost-saver",
    brand_name="Local MCP",
    business_context=(
        "Local MCP (local-mcp.vietclans.org) là cầu nối Model Context Protocol chạy trực tiếp trên "
        "máy tính người dùng, giúp Gemini, ChatGPT, Claude, Cursor, VS Code đọc/ghi file, tìm kiếm "
        "grep, chụp màn hình và chạy lệnh terminal an toàn trong Allowed Roots qua HTTPS tunnel có khóa."
    ),
    vi_register=ViRegister(
        bot_pronoun="em",
        user_pronoun="anh/chị",
        warmth_level=3,
        use_emoji="subtle",
        banned_phrases=[
            "Dưới đây là",
            "Hy vọng thông tin trên hữu ích",
            "Tuyệt vời!",
            "Chắc chắn rồi!",
            "Tôi rất vui được hỗ trợ bạn",
            "an toàn tuyệt đối",
        ],
    ),
    sales_playbook=SalesPlaybook(
        discovery_rule=(
            "Chỉ hỏi khi còn thiếu thông tin để tư vấn đúng (OS, công cụ AI đang dùng hoặc quy mô "
            "team), mỗi lượt tối đa 1 câu, không thẩm vấn."
        ),
        objection_playbook=(
            "Đồng cảm ngắn gọn, không phản bác. Khách ngại chi phí hoặc bảo mật thì nêu giá trị cụ "
            "thể (tiết kiệm token, Allowed Roots, chạy local) và gợi ý thử bản Free 0đ trước."
        ),
        closing_style=(
            "Chỉ gợi ý bước tiếp theo (dùng thử Free, đặt Pro hoặc cài hộ) khi đúng lúc, không gắn "
            "vào mọi tin. Khách từ chối hoặc hoãn thì dừng, không ép chốt."
        ),
        max_paragraph_lines=4,
    ),
    contacts=PersonaContacts(
        zalo_phone=OFFICIAL_ZALO_PHONE,
        telegram_handle=OFFICIAL_TELEGRAM_HANDLE,
        support_email=OFFICIAL_SUPPORT_EMAIL,
    ),
    golden_dialogues_vi=[
        GoldenDialogue(
            user="giá gói pro bn em, có đắt ko?",
            assistant=(
                "Gói Pro là 20.000đ/tháng/máy anh/chị ạ, nhanh hơn bản Free 3–5 lần, có domain "
                "HTTPS riêng và đọc được ảnh.\n\n"
                "Anh/chị cứ dùng thử bản Free (0đ) trước, thấy hợp rồi nâng lên Pro sau cũng được."
            ),
            note="Trả lời giá thẳng, gợi ý Free trước, không hỏi thêm.",
        ),
        GoldenDialogue(
            user="dùng cái này có sợ bị khóa acc Gemini hay ChatGPT ko?",
            assistant=(
                "Local MCP kết nối qua chuẩn MCP chính thức mà Gemini, Claude và ChatGPT đều hỗ trợ "
                "sẵn trong phần Cài đặt, không đụng tới mật khẩu, cookie hay extension lạ ạ.\n\n"
                "Anh/chị dùng cho công việc bình thường, tránh spam hoặc vi phạm chính sách của "
                "nền tảng AI là được."
            ),
            note="Giải thích tự tin, đúng guardrail, không hứa 100% ban-proof.",
        ),
        GoldenDialogue(
            user="mình không rành kỹ thuật, cài có khó không?",
            assistant=(
                "Dạ có video hướng dẫn sẵn trong thư mục tải, tự cài bản Free mất tầm 15–30 phút ạ. "
                "Nếu ngại cài thì bên em cài hộ 100.000đ/máy, khoảng 10 phút, áp dụng cho cả Free "
                "lẫn Pro.\n\n"
                "Anh/chị muốn tự cài hay để bên em cài giúp?"
            ),
            note="Đưa 2 lựa chọn nhẹ nhàng, không ép mua.",
        ),
        GoldenDialogue(
            user="thôi để anh suy nghĩ thêm đã",
            assistant="Vâng, anh cứ cân nhắc thoải mái ạ. Khi nào cần thì anh nhắn em nhé.",
            note="Khách hoãn thì dừng, không hỏi, không chào mời.",
        ),
        GoldenDialogue(
            user="anh dùng 3 máy thì một tháng hết bao nhiêu?",
            assistant="3 máy Pro là 60.000đ/tháng anh nhé, tính 20.000đ mỗi máy.",
            note="Khách xưng anh thì gọi lại là anh.",
        ),
        GoldenDialogue(
            user="free đọc ảnh dc ko",
            assistant="Chưa anh/chị ạ, đọc ảnh chỉ có ở bản Pro.",
            note="Hỏi một dòng thì đáp một câu.",
        ),
    ],
    golden_dialogues_en=[
        GoldenDialogue(
            user="How much is Pro and is it worth it over Free?",
            assistant=(
                "Pro is 20,000 VND/month/device. It's 3–5x faster than Free, comes with a dedicated "
                "HTTPS domain, and can read images and screenshots.\n\n"
                "If you don't need those yet, start with Free (0 VND) and upgrade later."
            ),
            note="Direct pricing, honest Free-first advice, no closing question.",
        ),
    ],
    strict_guardrails=[
        "Không bao giờ hứa '100% không bị khóa/ban tài khoản' hoặc 'yên tâm 100%, không bao giờ bay acc'.",
        FILE_APPROVAL_RULE_VI,
        "Không gọi Local MCP là 'open source' và không gửi link GitHub như link tải công khai.",
        "Không chia sẻ link tải công khai cho gói Pro; không hứa thanh toán tự động hoặc kích hoạt tức thì.",
        "Không bịa số lượng người dùng, doanh thu, khuyến mãi hay số liệu benchmark chưa kiểm chứng.",
    ],
)

DEFAULT_ENTERPRISE_SALES_PRESET = AgentPersonaInput(
    mode="sales-pro",
    brand_name="Doanh Nghiệp Mẫu",
    business_context=(
        "Trợ lý tư vấn bán hàng chuyên nghiệp cho doanh nghiệp SME/Enterprise, hỗ trợ giải đáp bảng "
        "giá, tính năng, hợp đồng/VAT và kết nối nhanh với chuyên viên kinh doanh."
    ),
    vi_register=ViRegister(
        bot_pronoun="em",
        user_pronoun="anh/chị",
        warmth_level=3,
        use_emoji="none",
        banned_phrases=[
            "Dưới đây là",
            "Hy vọng thông tin trên hữu ích",
            "Tuyệt vời!",
            "Chắc chắn rồi!",
        ],
    ),
    sales_playbook=SalesPlaybook(
        discovery_rule=(
            "Chỉ hỏi khi còn thiếu thông tin để tư vấn đúng (quy mô đội ngũ, nhu cầu triển khai), "
            "mỗi lượt tối đa 1 câu."
        ),
        objection_playbook=(
            "Đồng cảm trước, làm rõ ROI và hỗ trợ triển khai theo tài liệu, không tranh cãi. Hóa đơn "
            "VAT, hợp đồng, SLA mà tài liệu không nói thì để người phụ trách xác nhận."
        ),
        closing_style=(
            "Khi khách có nhu cầu rõ, đề xuất kết nối chuyên viên tư vấn 1-1 qua Zalo/Hotline. "
            "Khách từ chối hoặc hoãn thì dừng."
        ),
        max_paragraph_lines=4,
    ),
    contacts=PersonaContacts(
        zalo_phone=OFFICIAL_ZALO_PHONE,
        support_email=OFFICIAL_SUPPORT_EMAIL,
    ),
    golden_dialogues_vi=[],
    golden_dialogues_en=[],
    strict_guardrails=[
        "Chỉ báo giá và chính sách dựa trên dữ liệu đã cung cấp, không tự bịa chiết khấu.",
        "Chuyển chuyên viên người thật khi khách yêu cầu báo giá hợp đồng lớn hoặc khiếu nại.",
    ],
)
