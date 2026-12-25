"""Deterministic async lead slot memory extractor, merger, and SQLite store.

Parity with local-mcp-support-agent/src/conversations/lead-memory.ts (zero Cloudflare deps).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.agent.handoff_guard import is_official_phone
from app.agent.prompt import OFFICIAL_SUPPORT_EMAIL
from app.decision.turn_plan import PolicyState
from app.decision.types import SalesStageChoice
from app.llm.types import SupportLang
from app.storage.db import Database

logger = logging.getLogger(__name__)

SalesStage = SalesStageChoice

MAX_LIST_ITEMS = 8

_UNSET: Any = object()

_NAME_VI_RE = re.compile(
    r"(?:[Mm]ình|[Ee]m|[Aa]nh|[Cc]hị|[Tt]ôi)\s+tên\s+(?:là\s+)?"
    r"([A-ZÀ-Ỹ][a-zà-ỹ]{1,20}(?:\s+[A-ZÀ-Ỹ][a-zà-ỹ]{1,20})?)",
    re.UNICODE,
)
_NAME_EN_RE = re.compile(r"\b(?:my name is|My name is|I'm|I am)\s+([A-Z][a-z]{1,20})\b")

_SIZE_ORG_RE = re.compile(
    r"(?:team|nhóm|đội|công ty|cty|bên mình|bên em|org|company)\s*"
    r"(?:có|khoảng|tầm|gồm|of|around)?\s*"
    r"(\d{1,4}\s*(?:người|dev|nhân viên|thành viên|bạn|seats?|users?|devs?|people|members?))",
    re.IGNORECASE | re.UNICODE,
)
_SIZE_DIRECT_RE = re.compile(
    r"\b(\d{1,4}\s*(?:người|dev|nhân viên|seats?|users?|members?))\b",
    re.IGNORECASE | re.UNICODE,
)
_SOLO_RE = re.compile(
    r"(?:\bcá nhân\b|\bsolo\b|\bdùng một mình\b|\bdùng 1 mình\b)",
    re.IGNORECASE | re.UNICODE,
)

# "chưa muốn mua", "không cần cài": the opposite of a need. "không biết cài" and
# "không cài được" are still needs, so they stay.
_NEGATED_NEED_RE = re.compile(
    r"(?<!\w)(?:(?:không|khong|ko|k|hok|hông|chưa|chua|chẳng|chả|đừng|khỏi|khoi)(?:\s+(?:có|co))?"
    r"(?!\s+(?:biết|biet|rõ|ro|hiểu|hieu|rành|ranh|thể|the)\b)"
    r"|don't|do not|not|no)"
    r"(?:\s+[^\s,.;!?]+){0,3}?\s+"
    r"(?:mua|đăng ký|nâng cấp|cài|setup|install|triển khai|thanh toán|chuyển khoản|buy|purchase|upgrade)"
    r"(?!\w)(?![^,.;!?\n]{0,20}(?:được|đc|dc|nổi)(?!\w))[^,.;!?\n]*",
    re.IGNORECASE | re.UNICODE,
)
_NEGATABLE_NEEDS = frozenset({"Hỗ trợ cài đặt / setup", "Quan tâm mua / nâng cấp Pro"})

_NEED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?:\bvat\b|hóa đơn đỏ|hoá đơn đỏ|xuất hóa đơn|xuất hoá đơn|invoice)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Cần xuất hóa đơn VAT",
    ),
    (
        re.compile(r"(?:cài đặt|setup|install|triển khai|deploy)", re.IGNORECASE | re.UNICODE),
        "Hỗ trợ cài đặt / setup",
    ),
    (
        re.compile(
            r"(?:bảo mật|security|sandbox|offline|local|riêng tư|privacy)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Yêu cầu bảo mật / chạy local",
    ),
    (
        re.compile(
            r"(?:mua|đăng ký|nâng cấp|upgrade|license|key|thanh toán|chuyển khoản|buy|purchase)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Quan tâm mua / nâng cấp Pro",
    ),
    (
        re.compile(r"(?:dùng thử|trial|miễn phí|free)", re.IGNORECASE | re.UNICODE),
        "Muốn trải nghiệm / tìm hiểu bản Free",
    ),
    (
        re.compile(
            r"(?:team|nhóm|doanh nghiệp|công ty|enterprise|nhiều máy|multi)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Triển khai cho nhóm / doanh nghiệp",
    ),
    (
        re.compile(r"(?:windows|win 11|win10|wsl)", re.IGNORECASE | re.UNICODE),
        "Môi trường Windows / WSL",
    ),
    (
        re.compile(r"(?:macos|macbook|apple silicon|\bmac\b)", re.IGNORECASE | re.UNICODE),
        "Môi trường macOS",
    ),
    (
        re.compile(r"(?:linux|ubuntu)", re.IGNORECASE | re.UNICODE),
        "Môi trường Linux",
    ),
    (
        re.compile(r"(?:google drive|gdrive|đồng bộ|sync)", re.IGNORECASE | re.UNICODE),
        "Đồng bộ tài liệu / Google Drive",
    ),
)

_OBJECTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?:đắt|mắc|giá cao|hơi chát|expensive|too pricey|giảm giá|discount|ưu đãi|voucher)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Quan ngại về giá / hỏi ưu đãi",
    ),
    (
        re.compile(
            # AI clients (Cursor, ChatGPT...) connect to the product, so a name alone is not a
            # comparison. "vs" is also teencode for "với": "kết nối vs cursor".
            r"(?:so sánh|so với|khác gì|hơn gì|đối thủ|thay thế|compared? (?:to|with)|\bversus\b"
            r"|(?<!nối )(?<!dùng )(?<!chạy )(?<!xài )\bvs\b)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Đang so sánh với giải pháp khác",
    ),
    (
        re.compile(
            r"(?:khó cài|lỗi|không chạy|sợ khó|phức tạp|complicated)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Lo ngại khó cài đặt / lỗi kỹ thuật",
    ),
    (
        re.compile(
            r"(?:hỏi sếp|duyệt|cân nhắc|suy nghĩ thêm|để xem lại|think about it)",
            re.IGNORECASE | re.UNICODE,
        ),
        "Cần thêm thời gian cân nhắc / xin duyệt",
    ),
    (
        re.compile(r"(?:hoàn tiền|refund|bảo hành|cam kết)", re.IGNORECASE | re.UNICODE),
        "Hỏi chính sách hoàn tiền / bảo hành",
    ),
)

_PRODUCT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"local\s*mcp\s*pro|\bgói\s*pro\b|\bbản\s*pro\b|\bpro\s*plan\b",
            re.IGNORECASE | re.UNICODE,
        ),
        "Local MCP Pro",
    ),
    (
        re.compile(
            r"local\s*mcp\s*free|\bgói\s*free\b|\bbản\s*free\b|\bmiễn\s*phí\b",
            re.IGNORECASE | re.UNICODE,
        ),
        "Local MCP Free",
    ),
    (
        re.compile(r"enterprise|doanh\s*nghiệp|gói\s*team", re.IGNORECASE | re.UNICODE),
        "Gói Team / Enterprise",
    ),
    (
        re.compile(r"setup\s*dashboard|bảng\s*điều\s*khiển", re.IGNORECASE | re.UNICODE),
        "Setup Dashboard",
    ),
    (
        re.compile(r"local\s*mcp", re.IGNORECASE | re.UNICODE),
        "Local MCP",
    ),
)

_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)[\s.-]?[35789](?:[\s.-]?\d){8}(?!\d)")

_VALID_SALES_STAGES: frozenset[str] = frozenset(
    {"browsing", "discovery", "objection", "ready_to_buy", "support_escalation"}
)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass(slots=True)
class LeadState:
    needs: list[str] = field(default_factory=list)
    objections: list[str] = field(default_factory=list)
    products_discussed: list[str] = field(default_factory=list)
    stage: SalesStage = "discovery"
    updated_at: str = ""
    customer_name: str | None = None
    company_size: str | None = None
    contact_hint: str | None = None
    policy: PolicyState = field(default_factory=PolicyState)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "needs": list(self.needs),
            "objections": list(self.objections),
            "productsDiscussed": list(self.products_discussed),
            "stage": self.stage,
            "updatedAt": self.updated_at,
            "policy": self.policy.model_dump(),
        }
        if self.customer_name is not None:
            out["customerName"] = self.customer_name
        if self.company_size is not None:
            out["companySize"] = self.company_size
        if self.contact_hint is not None:
            out["contactHint"] = self.contact_hint
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LeadState:
        raw_stage = data.get("stage")
        stage: SalesStage = (
            raw_stage
            if isinstance(raw_stage, str) and raw_stage in _VALID_SALES_STAGES
            else "discovery"
        )  # type: ignore[assignment]
        raw_needs = data.get("needs")
        raw_objections = data.get("objections")
        raw_products = data.get("productsDiscussed")
        raw_updated = data.get("updatedAt")
        return cls(
            customer_name=data["customerName"]
            if isinstance(data.get("customerName"), str)
            else None,
            company_size=data["companySize"] if isinstance(data.get("companySize"), str) else None,
            needs=[x for x in raw_needs if isinstance(x, str)]
            if isinstance(raw_needs, list)
            else [],
            objections=[x for x in raw_objections if isinstance(x, str)]
            if isinstance(raw_objections, list)
            else [],
            products_discussed=[x for x in raw_products if isinstance(x, str)]
            if isinstance(raw_products, list)
            else [],
            stage=stage,
            contact_hint=data["contactHint"] if isinstance(data.get("contactHint"), str) else None,
            updated_at=raw_updated if isinstance(raw_updated, str) else _iso_utc(datetime.now(UTC)),
            policy=PolicyState.from_raw(data.get("policy")),
        )


@dataclass(slots=True)
class LeadExtractionResult:
    needs: list[str] = field(default_factory=list)
    objections: list[str] = field(default_factory=list)
    products_discussed: list[str] = field(default_factory=list)
    customer_name: str | None = None
    company_size: str | None = None
    contact_hint: str | None = None


def _dedupe_push(target: Sequence[str], items: Sequence[str]) -> list[str]:
    seen = {x.lower() for x in target}
    out = list(target)
    for item in items:
        clean = item.strip()
        if not clean:
            continue
        key = clean.lower()
        if key not in seen:
            seen.add(key)
            out.append(clean)
        if len(out) >= MAX_LIST_ITEMS:
            break
    return out


def extract_lead_signals(
    user_text: str,
    assistant_text: str = "",
    own_contacts: Sequence[str] = (),
) -> LeadExtractionResult:
    """Deterministic, zero-LLM-cost extractor for customer slots across Vietnamese & English."""
    text = unicodedata.normalize("NFC", f"{user_text}").strip()
    combined = unicodedata.normalize("NFC", f"{text}\n{assistant_text}")
    lower = text.lower()
    combined_lower = combined.lower()

    result = LeadExtractionResult()

    name_match = _NAME_VI_RE.search(text) or _NAME_EN_RE.search(text)
    if name_match and name_match.group(1):
        result.customer_name = name_match.group(1).strip()

    size_match = _SIZE_ORG_RE.search(text) or _SIZE_DIRECT_RE.search(text)
    if size_match and size_match.group(1):
        result.company_size = size_match.group(1).strip()
    elif _SOLO_RE.search(lower):
        result.company_size = "Cá nhân (1 người)"

    affirmed = _NEGATED_NEED_RE.sub(" ", lower)
    for pattern, label in _NEED_PATTERNS:
        if pattern.search(affirmed if label in _NEGATABLE_NEEDS else lower):
            result.needs.append(label)

    for pattern, label in _OBJECTION_PATTERNS:
        if pattern.search(lower):
            result.objections.append(label)

    for pattern, label in _PRODUCT_PATTERNS:
        if pattern.search(combined_lower):
            result.products_discussed.append(label)

    # Customers often paste the shop's own contacts back to ask whether they are right.
    own_lower = {c.lower() for c in (OFFICIAL_SUPPORT_EMAIL, *own_contacts)}
    emails = [e for e in _EMAIL_RE.findall(text) if e.lower() not in own_lower]
    phones = [p for p in _PHONE_RE.findall(text) if not is_official_phone(p, own_contacts)]
    if emails:
        result.contact_hint = emails[0]
    elif phones:
        result.contact_hint = re.sub(r"\D", "", phones[0])

    return result


def merge_lead_state(
    prev: LeadState | None,
    extracted: LeadExtractionResult,
    sales_stage: SalesStage | None = None,
    now: datetime | None = None,
    policy_state: PolicyState | None = None,
) -> LeadState:
    dt = now if now is not None else datetime.now(UTC)
    return LeadState(
        customer_name=extracted.customer_name
        if extracted.customer_name is not None
        else (prev.customer_name if prev else None),
        company_size=extracted.company_size
        if extracted.company_size is not None
        else (prev.company_size if prev else None),
        needs=_dedupe_push(prev.needs if prev else (), extracted.needs),
        objections=_dedupe_push(prev.objections if prev else (), extracted.objections),
        products_discussed=_dedupe_push(
            prev.products_discussed if prev else (),
            extracted.products_discussed,
        ),
        stage=sales_stage if sales_stage is not None else (prev.stage if prev else "discovery"),
        contact_hint=extracted.contact_hint
        if extracted.contact_hint is not None
        else (prev.contact_hint if prev else None),
        updated_at=_iso_utc(dt),
        policy=policy_state
        if policy_state is not None
        else (prev.policy if prev else PolicyState()),
    )


def has_meaningful_lead_state(state: LeadState | None) -> bool:
    if state is None:
        return False
    return bool(
        state.customer_name
        or state.company_size
        or state.contact_hint
        or state.needs
        or state.objections
        or state.products_discussed
    )


def format_customer_memory(
    state: LeadState | None,
    lang: SupportLang,
) -> str | None:
    if state is None or not (has_meaningful_lead_state(state) or state.policy.declined):
        return None
    lines: list[str] = []
    if lang == "vi":
        if state.customer_name:
            lines.append(f"- Tên khách hàng: {state.customer_name}")
        if state.company_size:
            lines.append(f"- Quy mô: {state.company_size}")
        if state.products_discussed:
            lines.append(f"- Sản phẩm/gói đã trao đổi: {', '.join(state.products_discussed)}")
        if state.needs:
            lines.append(f"- Nhu cầu đã nêu: {'; '.join(state.needs)}")
        if state.objections:
            lines.append(f"- Băn khoăn / rào cản: {'; '.join(state.objections)}")
        if state.contact_hint:
            lines.append(f"- Thông tin liên hệ khách cung cấp: {state.contact_hint}")
        lines.append(f"- Giai đoạn tư vấn gần nhất: {state.stage}")
        if state.policy.declined:
            lines.append("- Khách đã từ chối hoặc hoãn lúc này: không mời mua, không giục lại")
    else:
        if state.customer_name:
            lines.append(f"- Customer name: {state.customer_name}")
        if state.company_size:
            lines.append(f"- Team/company size: {state.company_size}")
        if state.products_discussed:
            lines.append(f"- Products discussed: {', '.join(state.products_discussed)}")
        if state.needs:
            lines.append(f"- Stated needs: {'; '.join(state.needs)}")
        if state.objections:
            lines.append(f"- Objections/concerns: {'; '.join(state.objections)}")
        if state.contact_hint:
            lines.append(f"- Contact hint: {state.contact_hint}")
        lines.append(f"- Last sales stage: {state.stage}")
        if state.policy.declined:
            lines.append("- The customer has declined for now: do not pitch or push again")
    return "\n".join(lines)


async def get_lead_state(db: Database, session_id: str) -> LeadState | None:
    if not session_id:
        return None
    try:
        row = await db.fetchone(
            "SELECT lead_state_json FROM conversations WHERE session_id = ?",
            (session_id,),
        )
        raw = row.get("lead_state_json") if row else None
        if not raw or not isinstance(raw, str):
            return None
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None
        return LeadState.from_dict(parsed)
    except Exception as exc:  # noqa: BLE001
        logger.warning("lead-memory: failed to read lead_state_json: %s", exc)
        return None


async def save_lead_state(db: Database, session_id: str, state: LeadState) -> None:
    if not session_id:
        return
    try:
        await db.execute(
            "UPDATE conversations SET lead_state_json = ?, sales_stage = COALESCE(?, sales_stage) "
            "WHERE session_id = ?",
            (json.dumps(state.to_dict(), ensure_ascii=False), state.stage, session_id),
            commit=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("lead-memory: failed to persist lead_state_json: %s", exc)


async def update_lead_state_for_turn(
    db: Database,
    *,
    session_id: str,
    user_text: str,
    assistant_text: str = "",
    sales_stage: SalesStage | None = None,
    existing_state: LeadState | None = _UNSET,
    now: datetime | None = None,
    policy_state: PolicyState | None = None,
    own_contacts: Sequence[str] = (),
) -> LeadState | None:
    if not session_id:
        return None
    prev = await get_lead_state(db, session_id) if existing_state is _UNSET else existing_state
    extracted = extract_lead_signals(user_text, assistant_text, own_contacts)
    next_state = merge_lead_state(prev, extracted, sales_stage, now, policy_state)
    has_news = sales_stage is not None or policy_state is not None
    if not has_news and not has_meaningful_lead_state(next_state):
        return prev
    await save_lead_state(db, session_id, next_state)
    return next_state
