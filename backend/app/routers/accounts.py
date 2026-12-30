from __future__ import annotations

import asyncio
import json
import random
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..config import Settings
from ..crypto import encrypt_json
from ..db import get_conn
from ..deps import get_app_settings, get_current_user
from ..services.runner import (
    AccountBusyError,
    compute_next_travel_check,
    normalize_snapshot_for_today,
    run_account,
    serialize_account_row,
)
from ..wb_protocol import (
    mask_credential_summary,
    poll_plugin_oauth,
    start_plugin_oauth,
    validate_and_probe,
)

router = APIRouter(tags=["accounts"])


class CreateAccountReq(BaseModel):
    alias: str = Field(..., min_length=1, max_length=64)
    group_tag: str = Field(default="", max_length=32)
    auth_channel: Literal["rt", "web"]
    raw_credential: str = Field(..., min_length=10)
    travel_auto: bool = True
    preferred_location_id: int | None = Field(default=None, ge=1, le=4)


class UpdateAccountReq(BaseModel):
    alias: str | None = Field(default=None, min_length=1, max_length=64)
    group_tag: str | None = Field(default=None, max_length=32)
    raw_credential: str | None = Field(default=None, min_length=10)
    enabled: bool | None = None
    travel_auto: bool | None = None
    preferred_location_id: int | None = Field(default=None, ge=1, le=4)
    clear_preferred_location: bool = False


class RunAccountReq(BaseModel):
    action: Literal["refresh", "checkin", "travel", "all"] = "all"


class OAuthPollReq(BaseModel):
    state: str = Field(..., min_length=6)
    alias: str = Field(..., min_length=1, max_length=64)
    group_tag: str = Field(default="", max_length=32)
    travel_auto: bool = True
    preferred_location_id: int | None = Field(default=None, ge=1, le=4)
    update_account_id: int | None = None


@router.get("/api/dashboard/summary")
def dashboard_summary(
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        rows = conn.execute(
            "SELECT health_status, snapshot_json, last_checkin_date, updated_at FROM wb_accounts WHERE user_id = ?",
            (user["id"],),
        ).fetchall()

    total_accounts = len(rows)
    checked_in_today = 0
    unchecked_today = 0
    abnormal_accounts = 0
    total_credits = 0.0
    expiring_48h_credits = 0.0
    traveling_accounts = 0

    for r in rows:
        if r["health_status"] in ("auth_expired", "error"):
            abnormal_accounts += 1
        snap = None
        if r["snapshot_json"]:
            try:
                snap = json.loads(r["snapshot_json"])
            except Exception:
                snap = None
        snap = normalize_snapshot_for_today(
            snap,
            tz=settings.tz,
            last_checkin_date=r["last_checkin_date"],
            updated_at=r["updated_at"],
        )
        if isinstance(snap, dict):
            if snap.get("today_checked_in"):
                checked_in_today += 1
            else:
                unchecked_today += 1
            credits = snap.get("available_credits")
            if credits is None:
                credits = snap.get("total_credits")
            if isinstance(credits, (int, float)):
                total_credits += float(credits)
            exp_credits = snap.get("expiring_48h_credits")
            if isinstance(exp_credits, (int, float)):
                expiring_48h_credits += float(exp_credits)
            travel = snap.get("travel") or {}
            if travel.get("state") == "traveling":
                traveling_accounts += 1
        else:
            unchecked_today += 1

    rounded_total = round(total_credits, 2)
    rounded_exp = round(expiring_48h_credits, 2)
    return {
        "total_accounts": total_accounts,
        "checked_in_today": checked_in_today,
        "unchecked_today": unchecked_today,
        "abnormal_accounts": abnormal_accounts,
        "total_credits": int(rounded_total) if rounded_total.is_integer() else rounded_total,
        "expiring_48h_credits": int(rounded_exp) if rounded_exp.is_integer() else rounded_exp,
        "traveling_accounts": traveling_accounts,
    }


@router.post("/api/accounts/oauth/start")
async def oauth_start(user: dict = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(start_plugin_oauth)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.post("/api/accounts/oauth/poll")
async def oauth_poll(
    body: OAuthPollReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    res = await asyncio.to_thread(poll_plugin_oauth, body.state)
    if res.get("status") != "completed":
        return res

    rt = res.get("refresh_token") or ""
    at = res.get("access_token") or ""
    if rt:
        channel = "rt"
        raw_cred = rt
    elif at:
        channel = "web"
        raw_cred = f"Bearer {at}"
    else:
        return {"status": "failed", "message": "授权响应缺少有效令牌"}

    try:
        cred, snapshot = await asyncio.to_thread(validate_and_probe, channel, raw_cred, settings.tz)
    except Exception as exc:
        return {"status": "failed", "message": f"授权成功但校验账号失败：{exc}"}

    cred_enc = encrypt_json(cred, settings.secret_key)
    masked = mask_credential_summary(channel, cred)
    next_travel = compute_next_travel_check(body.travel_auto, snapshot)

    with get_conn(settings.db_path) as conn:
        if body.update_account_id:
            existing = conn.execute(
                "SELECT id FROM wb_accounts WHERE id = ? AND user_id = ?",
                (body.update_account_id, user["id"]),
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
            conn.execute(
                """
                UPDATE wb_accounts
                SET alias = ?, group_tag = ?, auth_channel = ?, credential_enc = ?,
                    credential_masked = ?, travel_auto = ?, preferred_location_id = ?,
                    health_status = 'healthy', error_notified = 0, last_error = NULL,
                    snapshot_json = ?, next_travel_check_at = ?, updated_at = datetime('now')
                WHERE id = ? AND user_id = ?
                """,
                (
                    body.alias.strip(),
                    body.group_tag.strip(),
                    channel,
                    cred_enc,
                    masked,
                    1 if body.travel_auto else 0,
                    body.preferred_location_id,
                    json.dumps(snapshot, ensure_ascii=False),
                    next_travel,
                    body.update_account_id,
                    user["id"],
                ),
            )
            acc_id = body.update_account_id
        else:
            cur = conn.execute(
                """
                INSERT INTO wb_accounts (
                    user_id, alias, group_tag, auth_channel, credential_enc, credential_masked,
                    enabled, travel_auto, preferred_location_id, health_status, error_notified,
                    snapshot_json, next_travel_check_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 'healthy', 0, ?, ?)
                """,
                (
                    user["id"],
                    body.alias.strip(),
                    body.group_tag.strip(),
                    channel,
                    cred_enc,
                    masked,
                    1 if body.travel_auto else 0,
                    body.preferred_location_id,
                    json.dumps(snapshot, ensure_ascii=False),
                    next_travel,
                ),
            )
            acc_id = cur.lastrowid
        row = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (acc_id,)).fetchone()
    return {"status": "completed", "account": serialize_account_row(row, tz=settings.tz)}


@router.get("/api/accounts")
def list_accounts(
    group_tag: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    sql = "SELECT * FROM wb_accounts WHERE user_id = ?"
    params: list = [user["id"]]
    if group_tag:
        sql += " AND group_tag = ?"
        params.append(group_tag.strip())
    if keyword:
        sql += " AND (alias LIKE ? OR group_tag LIKE ?)"
        like = f"%{keyword.strip()}%"
        params.extend([like, like])
    sql += " ORDER BY id DESC"

    with get_conn(settings.db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"items": [serialize_account_row(r, tz=settings.tz) for r in rows]}


@router.post("/api/accounts")
async def create_account(
    body: CreateAccountReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    try:
        cred, snapshot = await asyncio.to_thread(
            validate_and_probe, body.auth_channel, body.raw_credential, settings.tz
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    cred_enc = encrypt_json(cred, settings.secret_key)
    masked = mask_credential_summary(body.auth_channel, cred)
    next_travel = compute_next_travel_check(body.travel_auto, snapshot)

    with get_conn(settings.db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO wb_accounts (
                user_id, alias, group_tag, auth_channel, credential_enc, credential_masked,
                enabled, travel_auto, preferred_location_id, health_status, error_notified,
                snapshot_json, next_travel_check_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 'healthy', 0, ?, ?)
            """,
            (
                user["id"],
                body.alias.strip(),
                body.group_tag.strip(),
                body.auth_channel,
                cred_enc,
                masked,
                1 if body.travel_auto else 0,
                body.preferred_location_id,
                json.dumps(snapshot, ensure_ascii=False),
                next_travel,
            ),
        )
        new_id = cur.lastrowid
        row = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (new_id,)).fetchone()
    return serialize_account_row(row, tz=settings.tz)


@router.patch("/api/accounts/{account_id}")
async def update_account(
    account_id: int,
    body: UpdateAccountReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        row = conn.execute(
            "SELECT * FROM wb_accounts WHERE id = ? AND user_id = ?",
            (account_id, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")

    updates: dict = {}
    if body.alias is not None:
        updates["alias"] = body.alias.strip()
    if body.group_tag is not None:
        updates["group_tag"] = body.group_tag.strip()
    if body.enabled is not None:
        updates["enabled"] = 1 if body.enabled else 0
    if body.travel_auto is not None:
        updates["travel_auto"] = 1 if body.travel_auto else 0
    if body.clear_preferred_location:
        updates["preferred_location_id"] = None
    elif body.preferred_location_id is not None:
        updates["preferred_location_id"] = body.preferred_location_id

    if body.raw_credential is not None:
        try:
            cred, snapshot = await asyncio.to_thread(
                validate_and_probe, row["auth_channel"], body.raw_credential, settings.tz
            )
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        updates["credential_enc"] = encrypt_json(cred, settings.secret_key)
        updates["credential_masked"] = mask_credential_summary(row["auth_channel"], cred)
        updates["health_status"] = "healthy"
        updates["error_notified"] = 0
        updates["last_error"] = None
        updates["snapshot_json"] = json.dumps(snapshot, ensure_ascii=False)
        t_auto = bool(updates.get("travel_auto", row["travel_auto"]))
        updates["next_travel_check_at"] = compute_next_travel_check(t_auto, snapshot)
    elif body.travel_auto is not None:
        existing_snap = {}
        if row["snapshot_json"]:
            try:
                existing_snap = json.loads(row["snapshot_json"])
            except Exception:
                existing_snap = {}
        updates["next_travel_check_at"] = compute_next_travel_check(body.travel_auto, existing_snap)

    if updates:
        set_clause = ", ".join(f"{k} = ?" for k in updates.keys()) + ", updated_at = datetime('now')"
        params = list(updates.values()) + [account_id, user["id"]]
        with get_conn(settings.db_path) as conn:
            conn.execute(f"UPDATE wb_accounts SET {set_clause} WHERE id = ? AND user_id = ?", params)

    with get_conn(settings.db_path) as conn:
        fresh = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (account_id,)).fetchone()
    return serialize_account_row(fresh, tz=settings.tz)


@router.delete("/api/accounts/{account_id}")
def delete_account(
    account_id: int,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        cur = conn.execute(
            "DELETE FROM wb_accounts WHERE id = ? AND user_id = ?",
            (account_id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
    return {"ok": True}


@router.post("/api/accounts/{account_id}/run")
async def manual_run_account(
    account_id: int,
    body: RunAccountReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        row = conn.execute(
            "SELECT id FROM wb_accounts WHERE id = ? AND user_id = ?",
            (account_id, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")

    try:
        return await run_account(settings, account_id, action=body.action, trigger_source="manual")
    except AccountBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


async def _run_batch_background(settings: Settings, account_ids: list[int], action: str) -> None:
    for idx, aid in enumerate(account_ids):
        if idx > 0:
            await asyncio.sleep(random.uniform(1.5, 4.0))
        try:
            await run_account(settings, aid, action=action, trigger_source="manual")
        except Exception:
            continue


@router.post("/api/accounts/run-all")
async def run_all_accounts(
    body: RunAccountReq,
    background_tasks: BackgroundTasks,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        rows = conn.execute(
            "SELECT id FROM wb_accounts WHERE user_id = ? AND enabled = 1 ORDER BY id ASC",
            (user["id"],),
        ).fetchall()
    account_ids = [r["id"] for r in rows]
    background_tasks.add_task(_run_batch_background, settings, account_ids, body.action)
    return {"accepted": True, "queued_count": len(account_ids)}


@router.get("/api/accounts/{account_id}/logs")
def get_account_logs(
    account_id: int,
    limit: int = Query(default=30, ge=1, le=200),
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        row = conn.execute(
            "SELECT id FROM wb_accounts WHERE id = ? AND user_id = ?",
            (account_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
        logs = conn.execute(
            """
            SELECT id, trigger_source, task_type, result_status, points_delta, message, created_at
            FROM task_logs
            WHERE account_id = ? AND user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (account_id, user["id"], limit),
        ).fetchall()
    return {"items": [dict(r) for r in logs]}
