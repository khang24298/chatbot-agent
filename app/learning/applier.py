"""Atomic apply and rollback engine for Active Learning proposals."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.hot_data.store import get_hot_data_source, upsert_hot_data_source
from app.hot_data.types import HotDataSourceConfig, UpsertHotDataSourceInput
from app.identity.admin import AdminActor, Permission
from app.learning.types import (
    GoldenQaProposalPayload,
    HotDataProposalPayload,
    KbProposalPayload,
    LearningProposal,
    PersonaProposalPayload,
    ProposalTargetType,
)
from app.persona.store import get_agent_persona, save_agent_persona
from app.rag.golden_qa import create_golden_qa, delete_golden_qa
from app.rag.kb_admin import delete_kb_doc, get_kb_doc, upsert_kb_doc

if TYPE_CHECKING:
    from app.routes import AppRuntime

logger = logging.getLogger(__name__)

TARGET_WRITE_PERMISSIONS: dict[ProposalTargetType, Permission] = {
    "kb": "kb:write",
    "hot_data": "hot:write",
    "persona": "persona:write",
    "golden_qa": "golden:write",
}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


class ProposalNotFoundError(LookupError):
    """Raised when a learning proposal ID does not exist."""


class ProposalPermissionError(PermissionError):
    """Raised when an actor lacks the target resource's write permission."""


class ProposalStateError(ValueError):
    """Raised when a proposal is in an invalid state or has an invalid payload."""


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def row_to_proposal(row: dict[str, Any]) -> LearningProposal:
    """Convert a SQLite `learning_proposals` row dict into a `LearningProposal` model."""
    return LearningProposal(
        id=str(row["id"]),
        run_id=row.get("run_id"),
        kind=row["kind"],
        target_type=row["target_type"],
        target_id=str(row.get("target_id") or ""),
        topic_key=str(row.get("topic_key") or ""),
        title=str(row["title"]),
        diagnosis=str(row["diagnosis"]),
        root_cause=row.get("root_cause"),
        confidence=float(row.get("confidence") or 0.7),
        priority=row.get("priority") or "medium",
        signal_count=int(row.get("signal_count") or 1),
        evidence_json=str(row.get("evidence_json") or "[]"),
        proposed_payload_json=str(row["proposed_payload_json"]),
        admin_edited_payload_json=row.get("admin_edited_payload_json"),
        rollback_snapshot_json=row.get("rollback_snapshot_json"),
        applied_result_json=row.get("applied_result_json"),
        status=row["status"],
        reviewed_by=row.get("reviewed_by"),
        review_note=row.get("review_note"),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        reviewed_at=row.get("reviewed_at"),
    )


def _assert_target_write_permission(actor: AdminActor, target_type: ProposalTargetType) -> None:
    required = TARGET_WRITE_PERMISSIONS.get(target_type)
    if required is None:
        raise ProposalStateError(f"Unsupported proposal target_type: {target_type}")
    if not actor.can(required):
        raise ProposalPermissionError(
            f"Actor '{actor.name}' (role={actor.role}) lacks '{required}' permission."
        )


def _parse_payload(
    target_type: ProposalTargetType,
    raw_payload: dict[str, Any],
) -> KbProposalPayload | HotDataProposalPayload | PersonaProposalPayload | GoldenQaProposalPayload:
    try:
        if target_type == "kb":
            return KbProposalPayload.model_validate(raw_payload)
        if target_type == "hot_data":
            return HotDataProposalPayload.model_validate(raw_payload)
        if target_type == "persona":
            return PersonaProposalPayload.model_validate(raw_payload)
        if target_type == "golden_qa":
            return GoldenQaProposalPayload.model_validate(raw_payload)
    except ValidationError as exc:
        raise ProposalStateError(f"Invalid payload for target_type={target_type}: {exc}") from exc
    raise ProposalStateError(f"Unsupported target_type: {target_type}")


def _replace_markdown_section(
    base: str,
    section_heading: str,
    replacement: str,
) -> str | None:
    """Replace the section matching `section_heading` up to the next same/higher-level heading."""
    target_match = _HEADING_RE.match(section_heading.strip())
    if not target_match:
        return None
    target_level = len(target_match.group(1))
    target_title = target_match.group(2).strip().casefold()

    lines = base.splitlines()
    start_idx: int | None = None
    end_idx: int = len(lines)

    for idx, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip().casefold()
        if start_idx is None:
            if title == target_title:
                start_idx = idx
        elif level <= target_level:
            end_idx = idx
            break

    if start_idx is None:
        return None

    clean_rep = replacement.strip()
    if not _HEADING_RE.match(clean_rep.splitlines()[0] if clean_rep else ""):
        clean_rep = f"{section_heading.strip()}\n\n{clean_rep}"

    before = "\n".join(lines[:start_idx]).rstrip()
    after = "\n".join(lines[end_idx:]).lstrip()
    parts = [p for p in (before, clean_rep, after) if p]
    return "\n\n".join(parts)


def _merge_kb_markdown(existing_content: str, payload: KbProposalPayload) -> str:
    proposed = payload.proposed_markdown.strip()
    if payload.mode == "create_doc" or not existing_content.strip():
        if payload.section_heading.strip() and not proposed.startswith("#"):
            return f"{payload.section_heading.strip()}\n\n{proposed}"
        return proposed

    if payload.mode == "replace_section":
        if payload.original_snippet and payload.original_snippet in existing_content:
            return existing_content.replace(payload.original_snippet, proposed, 1)
        if payload.section_heading.strip():
            replaced = _replace_markdown_section(
                existing_content, payload.section_heading, proposed
            )
            if replaced is not None:
                return replaced

    # append_section (or replace_section fallback when snippet/heading not found)
    section_text = proposed
    if payload.section_heading.strip() and not proposed.lstrip().startswith("#"):
        section_text = f"{payload.section_heading.strip()}\n\n{proposed}"
    return f"{existing_content.rstrip()}\n\n{section_text}"


async def _apply_kb(
    rt: AppRuntime,
    payload: KbProposalPayload,
    now_dt: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    existing = await get_kb_doc(rt.db, payload.source_id)
    if existing is not None:
        snapshot: dict[str, Any] = {
            "targetType": "kb",
            "existed": True,
            "sourceId": existing.source_id,
            "name": existing.name,
            "lang": existing.lang,
            "category": existing.category,
            "accessPolicy": existing.access_policy,
            "content": existing.content,
        }
        base_content = existing.content
        doc_name = payload.doc_name.strip() or existing.name
        lang = payload.lang or existing.lang
        category = payload.category or existing.category
        access_policy = payload.access_policy or existing.access_policy
    else:
        snapshot = {
            "targetType": "kb",
            "existed": False,
            "sourceId": payload.source_id,
        }
        base_content = ""
        doc_name = payload.doc_name.strip() or payload.source_id
        lang = payload.lang
        category = payload.category or "general"
        access_policy = payload.access_policy or "public"

    next_content = _merge_kb_markdown(base_content, payload)
    result = await upsert_kb_doc(
        rt.db,
        rt.kv,
        rt.vector_store,
        rt.get_embeddings(),
        source_id=payload.source_id,
        name=doc_name,
        lang=lang,  # type: ignore[arg-type]
        category=category,  # type: ignore[arg-type]
        content=next_content,
        access_policy=access_policy,  # type: ignore[arg-type]
        now=now_dt,
    )
    applied_result = {
        "targetType": "kb",
        "sourceId": result.source_id,
        "chunkCount": result.chunk_count,
        "kbVersion": result.kb_version,
    }
    return snapshot, applied_result


async def _apply_hot_data(
    rt: AppRuntime,
    payload: HotDataProposalPayload,
    now_dt: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    existing = await get_hot_data_source(rt.db, payload.hot_source_id)
    if existing is None:
        raise ProposalStateError(f"Hot-Data source not found: {payload.hot_source_id}")

    snapshot: dict[str, Any] = {
        "targetType": "hot_data",
        "existed": True,
        "hotSourceId": existing.id,
        "name": existing.name,
        "policyId": existing.policy_id,
        "inputMode": existing.input_mode,
        "tags": list(existing.tags),
        "lang": existing.lang,
        "injectMode": existing.inject_mode,
        "triggerKeywords": list(existing.trigger_keywords),
        "cachePolicy": existing.cache_policy,
        "sourceConfig": existing.source_config.to_api_dict(),
        "priority": existing.priority,
        "maxChars": existing.max_chars,
        "refreshIntervalMinutes": existing.refresh_interval_minutes,
        "enabled": existing.enabled,
        "cachedContent": existing.cached_content,
    }

    proposed = payload.proposed_content.strip()
    if payload.mode == "replace_full" or not existing.cached_content.strip():
        next_content = proposed
    else:
        next_content = f"{existing.cached_content.rstrip()}\n\n{proposed}"

    inp = UpsertHotDataSourceInput(
        name=existing.name,
        policyId=existing.policy_id,
        inputMode=existing.input_mode,
        tags=existing.tags,
        lang=existing.lang,
        injectMode=existing.inject_mode,
        triggerKeywords=existing.trigger_keywords,
        cachePolicy=existing.cache_policy,
        sourceConfig=existing.source_config,
        priority=existing.priority,
        maxChars=existing.max_chars,
        refreshIntervalMinutes=existing.refresh_interval_minutes,
        enabled=existing.enabled,
        inlineContent=next_content,
    )
    updated, hot_version = await upsert_hot_data_source(
        db=rt.db,
        kv=rt.kv,
        source_id=existing.id,
        data=inp,
        now=now_dt,
    )
    applied_result = {
        "targetType": "hot_data",
        "hotSourceId": updated.id,
        "hotVersion": hot_version,
    }
    return snapshot, applied_result


async def _apply_persona(
    rt: AppRuntime,
    payload: PersonaProposalPayload,
    now_dt: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    current = await get_agent_persona(rt.db, bypass_cache=True)
    current_dict = current.to_api_dict()
    snapshot: dict[str, Any] = {
        "targetType": "persona",
        "persona": current_dict,
    }

    next_dict = dict(current_dict)
    proposed = payload.proposed_value.strip()

    def _combine(old_val: str) -> str:
        if payload.mode == "replace" or not old_val.strip():
            return proposed
        return f"{old_val.rstrip()}\n\n{proposed}"

    if payload.field in ("productFactsVi", "productFactsEn"):
        next_dict[payload.field] = _combine(str(next_dict.get(payload.field) or ""))
    elif payload.field == "objectionPlaybook":
        sb = dict(next_dict.get("salesPlaybook") or {})
        sb["objectionPlaybook"] = _combine(str(sb.get("objectionPlaybook") or ""))[:800]
        next_dict["salesPlaybook"] = sb
    elif payload.field == "salesPlaybook":
        sb = dict(next_dict.get("salesPlaybook") or {})
        sb["closingStyle"] = _combine(str(sb.get("closingStyle") or ""))[:600]
        next_dict["salesPlaybook"] = sb
    elif payload.field == "customInstructions":
        guardrails = list(next_dict.get("strictGuardrails") or [])
        if payload.mode == "replace":
            guardrails = [proposed[:500]] if proposed else []
            next_dict["strictGuardrails"] = guardrails
        elif len(proposed) <= 500 and len(guardrails) < 25:
            if proposed not in guardrails:
                guardrails.append(proposed)
            next_dict["strictGuardrails"] = guardrails
        else:
            next_dict["businessContext"] = _combine(str(next_dict.get("businessContext") or ""))[
                :2000
            ]

    saved = await save_agent_persona(rt.db, next_dict, now=now_dt)

    applied_result = {
        "targetType": "persona",
        "field": payload.field,
        "personaVersion": saved.version,
    }
    return snapshot, applied_result


async def _apply_golden_qa(
    rt: AppRuntime,
    payload: GoldenQaProposalPayload,
    now_dt: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    snapshot: dict[str, Any] = {
        "targetType": "golden_qa",
        "existed": False,
    }
    record, total_count = await create_golden_qa(
        rt.db,
        rt.vector_store,
        rt.get_embeddings(),
        lang=payload.lang,
        question_text=payload.question_text,
        answer_text=payload.answer_text,
        tag=payload.tag,
        source_message_id=payload.source_message_id,
        enabled=True,
        now=lambda: now_dt,
    )
    applied_result = {
        "targetType": "golden_qa",
        "createdGoldenQaId": record.id,
        "goldenQaCount": total_count,
    }
    return snapshot, applied_result


async def apply_proposal(
    rt: AppRuntime,
    proposal_id: str,
    *,
    actor: AdminActor,
    edited_payload: dict[str, Any] | None = None,
    review_note: str | None = None,
) -> LearningProposal:
    """Validate permissions, snapshot state, and atomically apply a proposal to its target store."""
    row = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    if row is None:
        raise ProposalNotFoundError(f"Learning proposal not found: {proposal_id}")

    target_type: ProposalTargetType = row["target_type"]
    _assert_target_write_permission(actor, target_type)

    if row["status"] not in ("pending", "approved"):
        raise ProposalStateError(
            f"Proposal {proposal_id} cannot be applied from status '{row['status']}'."
        )

    raw_payload = (
        edited_payload
        if edited_payload is not None
        else json.loads(str(row["proposed_payload_json"]))
    )
    parsed_payload = _parse_payload(target_type, raw_payload)
    edited_json = (
        json.dumps(parsed_payload.model_dump(by_alias=True), ensure_ascii=False)
        if edited_payload is not None
        else row.get("admin_edited_payload_json")
    )

    now_dt = rt.now_dt()
    iso = _iso_utc(now_dt)

    try:
        if isinstance(parsed_payload, KbProposalPayload):
            snapshot, applied_result = await _apply_kb(rt, parsed_payload, now_dt)
        elif isinstance(parsed_payload, HotDataProposalPayload):
            snapshot, applied_result = await _apply_hot_data(rt, parsed_payload, now_dt)
        elif isinstance(parsed_payload, PersonaProposalPayload):
            snapshot, applied_result = await _apply_persona(rt, parsed_payload, now_dt)
        elif isinstance(parsed_payload, GoldenQaProposalPayload):
            snapshot, applied_result = await _apply_golden_qa(rt, parsed_payload, now_dt)
        else:
            raise ProposalStateError(f"Unsupported payload type for {target_type}")
    except ProposalStateError:
        raise
    except Exception as exc:
        logger.exception("learning-applier: failed to apply proposal %s", proposal_id)
        await rt.db.execute(
            """UPDATE learning_proposals
               SET status = 'failed',
                   applied_result_json = ?,
                   reviewed_by = ?,
                   review_note = ?,
                   updated_at = ?,
                   reviewed_at = ?
               WHERE id = ?""",
            (
                json.dumps({"error": str(exc)}, ensure_ascii=False),
                actor.name,
                review_note,
                iso,
                iso,
                proposal_id,
            ),
            commit=True,
        )
        raise

    await rt.db.execute(
        """UPDATE learning_proposals
           SET status = 'applied',
               admin_edited_payload_json = ?,
               rollback_snapshot_json = ?,
               applied_result_json = ?,
               reviewed_by = ?,
               review_note = ?,
               updated_at = ?,
               reviewed_at = ?
           WHERE id = ?""",
        (
            edited_json,
            json.dumps(snapshot, ensure_ascii=False),
            json.dumps(applied_result, ensure_ascii=False),
            actor.name,
            review_note,
            iso,
            iso,
            proposal_id,
        ),
        commit=True,
    )

    updated = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    assert updated is not None
    return row_to_proposal(updated)


async def rollback_proposal(
    rt: AppRuntime,
    proposal_id: str,
    *,
    actor: AdminActor,
    reason: str | None = None,
) -> LearningProposal:
    """Restore the pre-apply snapshot for an applied proposal and mark it rolled_back."""
    row = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    if row is None:
        raise ProposalNotFoundError(f"Learning proposal not found: {proposal_id}")

    target_type: ProposalTargetType = row["target_type"]
    _assert_target_write_permission(actor, target_type)

    if row["status"] != "applied":
        raise ProposalStateError(
            f"Proposal {proposal_id} cannot be rolled back from status '{row['status']}'."
        )
    if not row.get("rollback_snapshot_json"):
        raise ProposalStateError(f"Proposal {proposal_id} has no rollback snapshot.")

    snapshot = json.loads(str(row["rollback_snapshot_json"]))
    now_dt = rt.now_dt()
    iso = _iso_utc(now_dt)

    if target_type == "kb":
        if snapshot.get("existed"):
            await upsert_kb_doc(
                rt.db,
                rt.kv,
                rt.vector_store,
                rt.get_embeddings(),
                source_id=str(snapshot["sourceId"]),
                name=str(snapshot["name"]),
                lang=snapshot["lang"],
                category=snapshot["category"],
                content=str(snapshot["content"]),
                access_policy=snapshot["accessPolicy"],
                now=now_dt,
            )
        else:
            await delete_kb_doc(
                rt.db,
                rt.kv,
                rt.vector_store,
                source_id=str(snapshot["sourceId"]),
                now=now_dt,
            )
    elif target_type == "hot_data":
        inp = UpsertHotDataSourceInput(
            name=str(snapshot["name"]),
            policyId=str(snapshot["policyId"]),
            inputMode=snapshot["inputMode"],
            tags=list(snapshot.get("tags") or []),
            lang=snapshot["lang"],
            injectMode=snapshot["injectMode"],
            triggerKeywords=list(snapshot.get("triggerKeywords") or []),
            cachePolicy=snapshot["cachePolicy"],
            sourceConfig=HotDataSourceConfig.model_validate(snapshot.get("sourceConfig") or {}),
            priority=int(snapshot["priority"]),
            maxChars=int(snapshot["maxChars"]),
            refreshIntervalMinutes=int(snapshot["refreshIntervalMinutes"]),
            enabled=bool(snapshot["enabled"]),
            inlineContent=str(snapshot.get("cachedContent") or ""),
        )
        await upsert_hot_data_source(
            db=rt.db,
            kv=rt.kv,
            source_id=str(snapshot["hotSourceId"]),
            data=inp,
            now=now_dt,
        )
    elif target_type == "persona":
        await save_agent_persona(rt.db, snapshot["persona"], now=now_dt)
    elif target_type == "golden_qa":
        applied_res = json.loads(str(row.get("applied_result_json") or "{}"))
        created_id = applied_res.get("createdGoldenQaId")
        if created_id:
            await delete_golden_qa(rt.db, rt.vector_store, str(created_id), now=lambda: now_dt)
    else:
        raise ProposalStateError(f"Unsupported target_type for rollback: {target_type}")

    next_note = reason if reason is not None else row.get("review_note")
    await rt.db.execute(
        """UPDATE learning_proposals
           SET status = 'rolled_back',
               reviewed_by = ?,
               review_note = ?,
               updated_at = ?,
               reviewed_at = ?
           WHERE id = ?""",
        (actor.name, next_note, iso, iso, proposal_id),
        commit=True,
    )

    updated = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    assert updated is not None
    return row_to_proposal(updated)
