"""Admin Persona Studio, Decision Router & Golden Q&A routes (9 endpoints)."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.product_facts import (
    LAST_KNOWN_RELEASE,
    ProductFactContacts,
    build_vietnamese_product_facts,
)
from app.agent.prompt import (
    OFFICIAL_FREE_GDRIVE_URL,
    OFFICIAL_SUPPORT_EMAIL,
    OFFICIAL_TELEGRAM_HANDLE,
    OFFICIAL_ZALO_PHONE,
)
from app.decision.router import DecisionRouter, get_decision_config, save_decision_config
from app.decision.types import (
    DecisionConfigInput,
    DecisionInput,
    resolve_effective_route_tier,
)
from app.llm.types import SupportLang
from app.persona.store import get_agent_persona, save_agent_persona
from app.persona.types import (
    DEFAULT_ENTERPRISE_SALES_PRESET,
    DEFAULT_LOCAL_MCP_PERSONA_INPUT,
    AgentPersonaInput,
)
from app.rag.golden_qa import (
    GoldenQaTag,
    create_golden_qa,
    delete_golden_qa,
    get_golden_qa_count,
    list_golden_qa,
    update_golden_qa,
)
from app.routes import authorize_admin, get_runtime

router = APIRouter()


class DecisionTestBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str = ""
    lang: SupportLang | None = None
    mode: Literal["cost-saver", "sales-pro"] | None = None


class GoldenQaCreateBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lang: SupportLang = "vi"
    tag: GoldenQaTag = "general"
    question_text: str = Field(..., alias="questionText", min_length=2, max_length=1200)
    answer_text: str = Field(..., alias="answerText", min_length=2, max_length=4000)
    source_message_id: str | None = Field(default=None, alias="sourceMessageId", max_length=128)
    enabled: bool = True


class GoldenQaUpdateBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    lang: SupportLang | None = None
    tag: GoldenQaTag | None = None
    question_text: str | None = Field(
        default=None, alias="questionText", min_length=2, max_length=1200
    )
    answer_text: str | None = Field(default=None, alias="answerText", min_length=2, max_length=4000)
    enabled: bool | None = None


# ---------------------------------------------------------------------------
# Persona Studio (2 endpoints)
# ---------------------------------------------------------------------------


@router.get("/api/admin/persona")
async def api_admin_get_persona(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "persona:read")
    if auth_err is not None:
        return auth_err

    try:
        persona = await get_agent_persona(rt.db, bypass_cache=True)
        default_product_facts_vi = build_vietnamese_product_facts(
            ProductFactContacts(
                zalo=persona.contacts.zalo_phone or OFFICIAL_ZALO_PHONE,
                telegram=persona.contacts.telegram_handle or OFFICIAL_TELEGRAM_HANDLE,
                email=persona.contacts.support_email or OFFICIAL_SUPPORT_EMAIL,
                free_download_url=OFFICIAL_FREE_GDRIVE_URL,
                last_known_release=LAST_KNOWN_RELEASE,
            )
        )
        return JSONResponse(
            {
                "persona": persona.to_api_dict(),
                "defaults": {
                    "productFactsVi": default_product_facts_vi,
                    "lastKnownRelease": {
                        "version": LAST_KNOWN_RELEASE.version,
                        "publishedAt": LAST_KNOWN_RELEASE.published_at,
                    },
                },
                "presets": {
                    "localMcp": DEFAULT_LOCAL_MCP_PERSONA_INPUT.model_dump(
                        by_alias=True, exclude_none=True
                    ),
                    "enterpriseSales": DEFAULT_ENTERPRISE_SALES_PRESET.model_dump(
                        by_alias=True, exclude_none=True
                    ),
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc) or "Failed to load persona"}, status_code=500)


@router.put("/api/admin/persona")
async def api_admin_put_persona(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "persona:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
    except ValueError:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    try:
        parsed = AgentPersonaInput.model_validate(raw)
    except ValidationError as exc:
        return JSONResponse(
            {"error": "Invalid persona configuration", "details": exc.errors()},
            status_code=400,
        )

    try:
        saved = await save_agent_persona(rt.db, parsed, now=rt.now_dt())
        return JSONResponse({"ok": True, "persona": saved.to_api_dict()})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc) or "Failed to save persona"}, status_code=500)


# ---------------------------------------------------------------------------
# Decision Router (3 endpoints)
# ---------------------------------------------------------------------------


@router.get("/api/admin/decision-router")
async def api_admin_get_decision_router(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "router:read")
    if auth_err is not None:
        return auth_err

    try:
        cfg = await get_decision_config(rt.db, bypass_cache=True)
        return JSONResponse({"config": cfg.to_api_dict()})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            {"error": str(exc) or "Failed to load decision router config"},
            status_code=500,
        )


@router.put("/api/admin/decision-router")
async def api_admin_put_decision_router(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "router:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
    except ValueError:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    try:
        parsed = DecisionConfigInput.model_validate(raw)
    except ValidationError as exc:
        return JSONResponse(
            {"error": "Invalid decision router config", "details": exc.errors()},
            status_code=400,
        )

    # The chosen key is sent to an outside service, so only the vault owner may pick another one.
    if (
        parsed.api_key_env not in (None, "TYPESAFE_API_KEY", "OPENROUTER_API_KEY")
        and not request.state.admin_actor.can("secrets:write")
        and parsed.api_key_env != (await get_decision_config(rt.db, bypass_cache=True)).api_key_env
    ):
        return JSONResponse({"error": "Forbidden"}, status_code=403)

    try:
        saved = await save_decision_config(rt.db, parsed, now=rt.now_dt())
        return JSONResponse({"ok": True, "config": saved.to_api_dict()})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            {"error": str(exc) or "Failed to save decision router config"},
            status_code=500,
        )


@router.post("/api/admin/decision-router/test")
async def api_admin_test_decision_router(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "router:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
    except ValueError:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    if not isinstance(raw, dict):
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    raw_query = raw.get("query")
    query = raw_query.strip() if isinstance(raw_query, str) else ""
    if not query:
        return JSONResponse({"error": "query is required"}, status_code=400)

    lang: SupportLang = "en" if raw.get("lang") == "en" else "vi"
    mode: Literal["cost-saver", "sales-pro"] = (
        "cost-saver" if raw.get("mode") == "cost-saver" else "sales-pro"
    )

    try:
        decision_router = DecisionRouter(
            db=rt.db,
            config=rt.config,
            http_client=rt.http_client,
            now=rt.now,
        )
        persona = await get_agent_persona(rt.db)
        res = await decision_router.decide(
            DecisionInput(query=query, lang=lang, mode=mode, brand_name=persona.brand_name)
        )
        effective_tier = resolve_effective_route_tier(res.outcome, res.config)
        return JSONResponse(
            {
                "ok": True,
                "outcome": res.outcome.to_api_dict(),
                "effectiveTier": effective_tier,
                "config": res.config.to_api_dict(),
            }
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc) or "Decision test failed"}, status_code=500)


# ---------------------------------------------------------------------------
# Golden Q&A Flywheel (4 endpoints)
# ---------------------------------------------------------------------------


@router.get("/api/admin/golden-qa")
async def api_admin_list_golden_qa(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "golden:read")
    if auth_err is not None:
        return auth_err

    lang_param = request.query_params.get("lang")
    lang: SupportLang | None = (
        lang_param if lang_param in ("vi", "en") else None  # type: ignore[assignment]
    )
    tag = request.query_params.get("tag") or None
    include_disabled = (
        request.query_params.get("all") == "1"
        or request.query_params.get("includeDisabled") == "true"
    )

    items, count = await asyncio.gather(
        list_golden_qa(rt.db, lang=lang, tag=tag, include_disabled=include_disabled),
        get_golden_qa_count(rt.db),
    )
    return JSONResponse(
        {
            "ok": True,
            "count": count,
            "items": [item.to_api_dict() for item in items],
        }
    )


@router.post("/api/admin/golden-qa")
async def api_admin_create_golden_qa(request: Request) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "golden:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
    except ValueError:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    try:
        parsed = GoldenQaCreateBody.model_validate(raw)
    except ValidationError as exc:
        return JSONResponse(
            {"error": "Invalid Golden QA payload", "details": exc.errors()},
            status_code=400,
        )

    record, count = await create_golden_qa(
        rt.db,
        rt.vector_store,
        rt.get_embeddings(),
        lang=parsed.lang,
        tag=parsed.tag,
        question_text=parsed.question_text,
        answer_text=parsed.answer_text,
        source_message_id=parsed.source_message_id,
        enabled=parsed.enabled,
        now=rt.now,
    )
    return JSONResponse(
        {"ok": True, "record": record.to_api_dict(), "count": count},
        status_code=201,
    )


@router.put("/api/admin/golden-qa/{qa_id}")
async def api_admin_update_golden_qa(request: Request, qa_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "golden:write")
    if auth_err is not None:
        return auth_err

    try:
        raw = await request.json()
    except ValueError:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    try:
        parsed = GoldenQaUpdateBody.model_validate(raw)
    except ValidationError as exc:
        return JSONResponse(
            {"error": "Invalid Golden QA update", "details": exc.errors()},
            status_code=400,
        )

    record, count = await update_golden_qa(
        rt.db,
        rt.vector_store,
        rt.get_embeddings(),
        qa_id,
        lang=parsed.lang,
        tag=parsed.tag,
        question_text=parsed.question_text,
        answer_text=parsed.answer_text,
        enabled=parsed.enabled,
        now=rt.now,
    )
    if record is None:
        return JSONResponse({"error": "Golden QA not found"}, status_code=404)

    return JSONResponse({"ok": True, "record": record.to_api_dict(), "count": count})


@router.delete("/api/admin/golden-qa/{qa_id}")
async def api_admin_delete_golden_qa(request: Request, qa_id: str) -> JSONResponse:
    rt = get_runtime(request)
    auth_err = await authorize_admin(request, "golden:write")
    if auth_err is not None:
        return auth_err

    deleted, count = await delete_golden_qa(
        rt.db,
        rt.vector_store,
        qa_id,
        now=rt.now,
    )
    if not deleted:
        return JSONResponse({"error": "Golden QA not found"}, status_code=404)

    return JSONResponse({"ok": True, "deleted": True, "count": count})
