"""Admin routes for Active Learning & Proactive Follow-Up."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.identity.admin import AdminActor
from app.learning.applier import (
    ProposalNotFoundError,
    ProposalPermissionError,
    ProposalStateError,
    apply_proposal,
    rollback_proposal,
    row_to_proposal,
)
from app.learning.config_store import load_learning_config, save_learning_config
from app.learning.synthesizer import run_daily_learning_synthesis
from app.learning.types import ActiveLearningConfig, LearningSignal
from app.routes import AppRuntime, authorize_admin, get_runtime, set_audit_target

logger = logging.getLogger(__name__)
STALE_RUN_TIMEOUT_MINUTES = 15

router = APIRouter()


class _ApproveBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    edited_payload: dict[str, Any] | None = Field(default=None, alias="editedPayload")
    review_note: str | None = Field(default=None, max_length=2000, alias="reviewNote")


class _RejectBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    review_note: str | None = Field(default=None, max_length=2000, alias="reviewNote")


class _RollbackBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    reason: str | None = Field(default=None, max_length=2000)


class _RunBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    dry_run: bool = Field(default=False, alias="dryRun")
    since_hours: int | None = Field(default=None, ge=1, le=720, alias="sinceHours")


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


async def _parse_optional_body[T: BaseModel](request: Request, model: type[T]) -> T | JSONResponse:
    raw = await request.body()
    if not raw or not raw.strip():
        return model()
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(part) for part in first["loc"])
        return _error(f"{field}: {first['msg']}" if field else str(first["msg"]))
    except ValueError:
        return _error("Invalid JSON body")


def _row_to_signal(row: dict[str, Any]) -> dict[str, Any]:
    sig = LearningSignal(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        message_id=row.get("message_id"),
        trigger_message_id=row.get("trigger_message_id"),
        lang=str(row.get("lang") or "vi"),
        channel=str(row.get("channel") or "website"),
        signal_type=row["signal_type"],
        polarity=row["polarity"],
        priority=int(row.get("priority") or 1),
        confidence=float(row.get("confidence") or 1.0),
        reason=row.get("reason"),
        user_question=row.get("user_question"),
        assistant_answer=row.get("assistant_answer"),
        followup_text=row.get("followup_text"),
        decision_json=row.get("decision_json"),
        status=row.get("status") or "new",
        judge_reason=row.get("judge_reason"),
        proposal_id=row.get("proposal_id"),
        created_at=str(row["created_at"]),
        processed_at=row.get("processed_at"),
    )
    return sig.model_dump(by_alias=True)


def _row_to_run(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row["id"]),
        "triggerSource": row["trigger_source"],
        "status": row["status"],
        "signalsScanned": int(row.get("signals_scanned") or 0),
        "signalsConfirmed": int(row.get("signals_confirmed") or 0),
        "signalsDismissed": int(row.get("signals_dismissed") or 0),
        "proposalsCreated": int(row.get("proposals_created") or 0),
        "proposalsMerged": int(row.get("proposals_merged") or 0),
        "errorMessage": row.get("error_message"),
        "startedAt": row["started_at"],
        "finishedAt": row.get("finished_at"),
    }


def _safe_json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def _clamp_int(raw: str | None, default: int, *, lo: int, hi: int) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        return max(lo, min(hi, int(raw)))
    except ValueError:
        return default


@router.get("/api/admin/learning/overview")
async def api_admin_learning_overview(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:read")) is not None:
        return auth_err

    rt = get_runtime(request)
    pending_rows = await rt.db.fetchall(
        """SELECT kind, COUNT(*) AS cnt
           FROM learning_proposals
           WHERE status = 'pending'
           GROUP BY kind"""
    )
    fixes = 0
    wins = 0
    for r in pending_rows:
        if r["kind"] == "fix":
            fixes = int(r["cnt"] or 0)
        elif r["kind"] == "reinforce":
            wins = int(r["cnt"] or 0)

    seven_days_ago = _iso_utc(rt.now_dt() - timedelta(days=7))
    applied_row = await rt.db.fetchone(
        """SELECT COUNT(*) AS cnt
           FROM learning_proposals
           WHERE status = 'applied' AND reviewed_at >= ?""",
        (seven_days_ago,),
    )
    applied_7d = int((applied_row or {}).get("cnt") or 0)

    last_run_row = await rt.db.fetchone(
        """SELECT * FROM learning_runs
           ORDER BY started_at DESC
           LIMIT 1"""
    )
    config = await load_learning_config(rt.db)

    return JSONResponse(
        {
            "pending": {"fixes": fixes, "wins": wins, "total": fixes + wins},
            "applied7d": applied_7d,
            "lastRun": _row_to_run(last_run_row),
            "config": config.to_api_dict(),
        }
    )


@router.get("/api/admin/learning/proposals")
async def api_admin_learning_list_proposals(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:read")) is not None:
        return auth_err

    rt = get_runtime(request)
    qp = request.query_params
    status = qp.get("status", "").strip()
    kind = qp.get("kind", "").strip()
    target_type = qp.get("targetType", "").strip()
    limit = _clamp_int(qp.get("limit"), 50, lo=1, hi=200)
    offset = _clamp_int(qp.get("offset"), 0, lo=0, hi=100_000)

    clauses: list[str] = []
    params: list[Any] = []
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if kind and kind != "all":
        clauses.append("kind = ?")
        params.append(kind)
    if target_type and target_type != "all":
        clauses.append("target_type = ?")
        params.append(target_type)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    count_row = await rt.db.fetchone(
        f"SELECT COUNT(*) AS cnt FROM learning_proposals {where_sql}",
        tuple(params),
    )
    total = int((count_row or {}).get("cnt") or 0)

    rows = await rt.db.fetchall(
        f"""SELECT * FROM learning_proposals
            {where_sql}
            ORDER BY
              CASE priority WHEN 'high' THEN 3 WHEN 'medium' THEN 2 ELSE 1 END DESC,
              signal_count DESC,
              created_at DESC
            LIMIT ? OFFSET ?""",
        (*params, limit, offset),
    )
    proposals = [row_to_proposal(r).model_dump(by_alias=True) for r in rows]
    return JSONResponse({"proposals": proposals, "total": total})


@router.get("/api/admin/learning/proposals/{proposal_id}")
async def api_admin_learning_get_proposal(request: Request, proposal_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:read")) is not None:
        return auth_err

    rt = get_runtime(request)
    row = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    if row is None:
        return _error("Proposal not found", status=404)

    prop = row_to_proposal(row)
    signal_rows = await rt.db.fetchall(
        """SELECT * FROM learning_signals
           WHERE proposal_id = ?
           ORDER BY priority DESC, created_at ASC""",
        (proposal_id,),
    )
    return JSONResponse(
        {
            "proposal": prop.model_dump(by_alias=True),
            "signals": [_row_to_signal(s) for s in signal_rows],
            "evidence": _safe_json_loads(prop.evidence_json, []),
        }
    )


@router.post("/api/admin/learning/proposals/{proposal_id}/approve")
async def api_admin_learning_approve_proposal(request: Request, proposal_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:write")) is not None:
        return auth_err

    body = await _parse_optional_body(request, _ApproveBody)
    if isinstance(body, JSONResponse):
        return body

    set_audit_target(request, f"proposal:{proposal_id}")
    rt = get_runtime(request)
    actor: AdminActor = request.state.admin_actor

    try:
        updated = await apply_proposal(
            rt,
            proposal_id,
            actor=actor,
            edited_payload=body.edited_payload,
            review_note=body.review_note,
        )
    except ProposalNotFoundError as exc:
        return _error(str(exc), status=404)
    except ProposalPermissionError as exc:
        return _error(str(exc), status=403)
    except ProposalStateError as exc:
        status_code = 400 if "Invalid payload" in str(exc) else 409
        return _error(str(exc), status=status_code)

    return JSONResponse(
        {
            "proposal": updated.model_dump(by_alias=True),
            "appliedResult": _safe_json_loads(updated.applied_result_json, {}),
        }
    )


@router.post("/api/admin/learning/proposals/{proposal_id}/reject")
async def api_admin_learning_reject_proposal(request: Request, proposal_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:write")) is not None:
        return auth_err

    body = await _parse_optional_body(request, _RejectBody)
    if isinstance(body, JSONResponse):
        return body

    set_audit_target(request, f"proposal:{proposal_id}")
    rt = get_runtime(request)
    actor: AdminActor = request.state.admin_actor

    row = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    if row is None:
        return _error(f"Learning proposal not found: {proposal_id}", status=404)
    if row["status"] not in ("pending", "approved"):
        return _error(
            f"Proposal {proposal_id} cannot be rejected from status '{row['status']}'.",
            status=409,
        )

    iso = _iso_utc(rt.now_dt())
    await rt.db.execute(
        """UPDATE learning_proposals
           SET status = 'rejected',
               reviewed_by = ?,
               review_note = ?,
               updated_at = ?,
               reviewed_at = ?
           WHERE id = ?""",
        (actor.name, body.review_note, iso, iso, proposal_id),
        commit=True,
    )
    updated = await rt.db.fetchone(
        "SELECT * FROM learning_proposals WHERE id = ?",
        (proposal_id,),
    )
    assert updated is not None
    return JSONResponse({"proposal": row_to_proposal(updated).model_dump(by_alias=True)})


@router.post("/api/admin/learning/proposals/{proposal_id}/rollback")
async def api_admin_learning_rollback_proposal(request: Request, proposal_id: str) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:write")) is not None:
        return auth_err

    body = await _parse_optional_body(request, _RollbackBody)
    if isinstance(body, JSONResponse):
        return body

    set_audit_target(request, f"proposal:{proposal_id}")
    rt = get_runtime(request)
    actor: AdminActor = request.state.admin_actor

    try:
        updated = await rollback_proposal(
            rt,
            proposal_id,
            actor=actor,
            reason=body.reason,
        )
    except ProposalNotFoundError as exc:
        return _error(str(exc), status=404)
    except ProposalPermissionError as exc:
        return _error(str(exc), status=403)
    except ProposalStateError as exc:
        return _error(str(exc), status=409)

    return JSONResponse({"proposal": updated.model_dump(by_alias=True)})


@router.get("/api/admin/learning/signals")
async def api_admin_learning_list_signals(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:read")) is not None:
        return auth_err

    rt = get_runtime(request)
    qp = request.query_params
    status = qp.get("status", "").strip()
    signal_type = qp.get("signalType", "").strip()
    polarity = qp.get("polarity", "").strip()
    limit = _clamp_int(qp.get("limit"), 50, lo=1, hi=200)

    clauses: list[str] = []
    params: list[Any] = []
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if signal_type and signal_type != "all":
        clauses.append("signal_type = ?")
        params.append(signal_type)
    if polarity and polarity != "all":
        clauses.append("polarity = ?")
        params.append(polarity)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = await rt.db.fetchall(
        f"""SELECT * FROM learning_signals
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ?""",
        (*params, limit),
    )
    return JSONResponse({"signals": [_row_to_signal(r) for r in rows]})


async def _run_synthesis_in_background(
    rt: AppRuntime,
    *,
    run_id: str,
    since_hours: int | None,
) -> None:
    try:
        await run_daily_learning_synthesis(
            rt,
            trigger_source="manual",
            dry_run=False,
            since_hours=since_hours,
            force=True,
            existing_run_id=run_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("admin-learning: background synthesis run %s failed", run_id)
        try:
            await rt.db.execute(
                """UPDATE learning_runs
                   SET status = 'failed',
                       error_message = ?,
                       finished_at = ?
                   WHERE id = ? AND status = 'running'""",
                (str(exc)[:1000], _iso_utc(rt.now_dt()), run_id),
                commit=True,
            )
        except Exception:  # noqa: BLE001
            logger.warning("admin-learning: could not mark run %s as failed", run_id)


@router.post("/api/admin/learning/run")
async def api_admin_learning_trigger_run(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:write")) is not None:
        return auth_err

    body = await _parse_optional_body(request, _RunBody)
    if isinstance(body, JSONResponse):
        return body

    set_audit_target(request, "learning:run")
    rt = get_runtime(request)

    if body.dry_run:
        try:
            res = await run_daily_learning_synthesis(
                rt,
                trigger_source="manual",
                dry_run=True,
                since_hours=body.since_hours,
                force=True,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(f"Learning synthesis failed: {exc}", status=500)
        return JSONResponse({"run": res.to_api_dict()})

    now_dt = rt.now_dt()
    now_iso = _iso_utc(now_dt)
    stale_cutoff = _iso_utc(now_dt - timedelta(minutes=STALE_RUN_TIMEOUT_MINUTES))
    await rt.db.execute(
        """UPDATE learning_runs
           SET status = 'failed',
               error_message = 'Run timed out or was interrupted.',
               finished_at = ?
           WHERE status = 'running' AND started_at < ?""",
        (now_iso, stale_cutoff),
        commit=True,
    )

    active_row = await rt.db.fetchone(
        """SELECT * FROM learning_runs
           WHERE status = 'running'
           ORDER BY started_at DESC
           LIMIT 1"""
    )
    if active_row is not None:
        return JSONResponse(
            {
                "error": "Đang có lượt tổng hợp đang chạy.",
                "run": _row_to_run(active_row),
            },
            status_code=409,
        )

    run_id = str(uuid.uuid4())
    await rt.db.execute(
        """INSERT INTO learning_runs (
             id, trigger_source, status, started_at
           ) VALUES (?, 'manual', 'running', ?)""",
        (run_id, now_iso),
        commit=True,
    )
    inserted_row = await rt.db.fetchone(
        "SELECT * FROM learning_runs WHERE id = ?",
        (run_id,),
    )
    rt.schedule_background(
        _run_synthesis_in_background(
            rt,
            run_id=run_id,
            since_hours=body.since_hours,
        )
    )
    return JSONResponse(
        {
            "accepted": True,
            "background": True,
            "message": "Đã bắt đầu tổng hợp nền. Hệ thống sẽ cập nhật và thông báo khi hoàn tất.",
            "run": _row_to_run(inserted_row),
        },
        status_code=202,
    )


@router.get("/api/admin/learning/config")
async def api_admin_learning_get_config(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:read")) is not None:
        return auth_err

    rt = get_runtime(request)
    cfg = await load_learning_config(rt.db)
    return JSONResponse({"config": cfg.to_api_dict()})


@router.put("/api/admin/learning/config")
async def api_admin_learning_update_config(request: Request) -> JSONResponse:
    if (auth_err := await authorize_admin(request, "learning:write")) is not None:
        return auth_err

    try:
        raw = await request.json()
    except ValueError:
        return _error("Invalid JSON body")

    set_audit_target(request, "learning:config")
    rt = get_runtime(request)
    try:
        ActiveLearningConfig.model_validate(raw)
        saved = await save_learning_config(rt.db, raw, now=rt.now_dt())
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(part) for part in first["loc"])
        return _error(f"{field}: {first['msg']}" if field else str(first["msg"]))

    return JSONResponse({"config": saved.to_api_dict()})
