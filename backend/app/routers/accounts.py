from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from ..config import Settings
from ..crypto import decrypt_json, encrypt_json
from ..db import get_conn
from ..deps import get_app_settings, get_current_user
from ..services.runner import (
    AccountBusyError,
    account_lock,
    compute_next_travel_check,
    normalize_snapshot_for_today,
    run_account,
    serialize_account_row,
)
from ..wb_protocol import (
    AuthExpiredError,
    exchange_refresh_token_full,
    fetch_local_account_meta,
    mask_credential_summary,
    parse_rt_input,
    poll_plugin_oauth,
    start_plugin_oauth,
    token_subject,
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
    # 桌面端从本机 .info 导入时附带的账号资料，含 PII，只能加密入库
    local_account_meta: dict[str, Any] | None = None


class UpdateAccountReq(BaseModel):
    alias: str | None = Field(default=None, min_length=1, max_length=64)
    group_tag: str | None = Field(default=None, max_length=32)
    raw_credential: str | None = Field(default=None, min_length=10)
    enabled: bool | None = None
    travel_auto: bool | None = None
    preferred_location_id: int | None = Field(default=None, ge=1, le=4)
    clear_preferred_location: bool = False
    local_account_meta: dict[str, Any] | None = None


class RunAccountReq(BaseModel):
    action: Literal["refresh", "checkin", "travel", "all"] = "all"


class OAuthPollReq(BaseModel):
    state: str = Field(..., min_length=6)
    alias: str = Field(..., min_length=1, max_length=64)
    group_tag: str = Field(default="", max_length=32)
    travel_auto: bool = True
    preferred_location_id: int | None = Field(default=None, ge=1, le=4)
    update_account_id: int | None = None


def _meta_uid(meta: Any) -> str | None:
    account = meta.get("account") if isinstance(meta, dict) else None
    uid = account.get("uid") if isinstance(account, dict) else None
    return str(uid) if uid else None


def _cred_uid(cred: dict[str, Any]) -> str | None:
    """账号归属：优先导入资料里的 uid，否则读 RT 的 sub。OAuth/粘贴入库没有资料。"""
    return _meta_uid(cred.get("local_account_meta")) or token_subject(str(cred.get("rt") or ""))


def _rt_uid(raw_credential: str, meta: Any = None) -> str | None:
    uid = _meta_uid(meta)
    if uid:
        return uid
    try:
        return token_subject(parse_rt_input(raw_credential)["rt"])
    except ValueError:
        return None


def _pop_access_token(cred: dict[str, Any]) -> str | None:
    token = cred.pop("_access_token", None)
    return str(token) if token else None


def _account_payload(
    row: Any,
    settings: Settings,
    *,
    client_sync: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = serialize_account_row(row, tz=settings.tz)
    if client_sync:
        payload["client_sync"] = client_sync
    return payload


def _load_credential(row: Any, settings: Settings) -> dict[str, Any]:
    """解密已存凭据；密钥不匹配等无法解密的情况按空凭据处理，允许用户重新录入覆盖。"""
    try:
        return decrypt_json(row["credential_enc"], settings.secret_key)
    except ValueError:
        return {}


def _find_account_by_uid(settings: Settings, user_id: int, uid: str) -> int | None:
    """在当前用户的 RT 账号中按 uid 查找，避免重复导入同一个本机账号。"""
    with get_conn(settings.db_path) as conn:
        rows = conn.execute(
            "SELECT id, credential_enc FROM wb_accounts WHERE user_id = ? AND auth_channel = 'rt'",
            (user_id,),
        ).fetchall()
    for row in rows:
        if _cred_uid(_load_credential(row, settings)) == uid:
            return row["id"]
    return None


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

    async def probe_and_pack():
        try:
            cred, snapshot = await asyncio.to_thread(validate_and_probe, channel, raw_cred, settings.tz)
        except Exception as exc:
            return None, {"status": "failed", "message": f"授权成功但校验账号失败：{exc}"}
        _pop_access_token(cred)
        packed = {
            "cred_enc": encrypt_json(cred, settings.secret_key),
            "masked": mask_credential_summary(channel, cred),
            "snapshot": snapshot,
            "next_travel": compute_next_travel_check(body.travel_auto, snapshot),
            "uid": _cred_uid(cred) if channel == "rt" else None,
        }
        return packed, None

    existing_id = body.update_account_id
    if existing_id:
        async with account_lock(existing_id):
            packed, err = await probe_and_pack()
            if err:
                return err
            return _oauth_store_account(settings, user, existing_id, body, channel, packed, preserve_alias=False)

    packed, err = await probe_and_pack()
    if err:
        return err
    if packed["uid"]:
        existing_id = _find_account_by_uid(settings, user["id"], packed["uid"])
        if existing_id:
            async with account_lock(existing_id):
                packed, err = await probe_and_pack()
                if err:
                    return err
                return _oauth_store_account(
                    settings, user, existing_id, body, channel, packed, preserve_alias=True
                )
    return _oauth_store_account(settings, user, None, body, channel, packed, preserve_alias=False)


def _oauth_store_account(
    settings: Settings,
    user: dict,
    existing_id: int | None,
    body: OAuthPollReq,
    channel: str,
    packed: dict[str, Any],
    preserve_alias: bool,
):
    with get_conn(settings.db_path) as conn:
        if existing_id:
            existing = conn.execute(
                "SELECT id, alias, group_tag FROM wb_accounts WHERE id = ? AND user_id = ?",
                (existing_id, user["id"]),
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
            alias = existing["alias"] if preserve_alias else body.alias.strip()
            group_tag = existing["group_tag"] if preserve_alias else body.group_tag.strip()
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
                    alias,
                    group_tag,
                    channel,
                    packed["cred_enc"],
                    packed["masked"],
                    1 if body.travel_auto else 0,
                    body.preferred_location_id,
                    json.dumps(packed["snapshot"], ensure_ascii=False),
                    packed["next_travel"],
                    existing_id,
                    user["id"],
                ),
            )
            acc_id = existing_id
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
                    packed["cred_enc"],
                    packed["masked"],
                    1 if body.travel_auto else 0,
                    body.preferred_location_id,
                    json.dumps(packed["snapshot"], ensure_ascii=False),
                    packed["next_travel"],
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
    uid = _rt_uid(body.raw_credential, body.local_account_meta) if body.auth_channel == "rt" else None
    if uid:
        existing_id = _find_account_by_uid(settings, user["id"], uid)
        if existing_id is not None:
            # 重复导入同一本机账号：只更新凭据，保留用户已设置的别名、分组等
            return await update_account(
                existing_id,
                UpdateAccountReq(raw_credential=body.raw_credential, local_account_meta=body.local_account_meta),
                user,
                settings,
            )

    try:
        cred, snapshot = await asyncio.to_thread(
            validate_and_probe, body.auth_channel, body.raw_credential, settings.tz
        )
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    access_token = _pop_access_token(cred)
    if body.auth_channel == "rt" and body.local_account_meta:
        cred["local_account_meta"] = body.local_account_meta
    if body.auth_channel == "rt":
        uid = uid or _cred_uid(cred)
        if uid:
            existing_id = _find_account_by_uid(settings, user["id"], uid)
            if existing_id is not None:
                return await update_account(
                    existing_id,
                    UpdateAccountReq(raw_credential=body.raw_credential, local_account_meta=body.local_account_meta),
                    user,
                    settings,
                )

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
    client_sync = None
    if body.local_account_meta and access_token:
        client_sync = {"accessToken": access_token, "refreshToken": str(cred.get("rt") or "")}
    return _account_payload(row, settings, client_sync=client_sync)


@router.patch("/api/accounts/{account_id}")
async def update_account(
    account_id: int,
    body: UpdateAccountReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    # 刷新或改写 RT 时与签到、切号共用同一把锁，避免后写库的一方盖掉刚轮换的令牌
    if body.raw_credential is not None or body.local_account_meta is not None:
        async with account_lock(account_id):
            return await _update_account_locked(account_id, body, user, settings)
    return await _update_account_locked(account_id, body, user, settings)


async def _update_account_locked(
    account_id: int,
    body: UpdateAccountReq,
    user: dict,
    settings: Settings,
):
    with get_conn(settings.db_path) as conn:
        row = conn.execute(
            "SELECT * FROM wb_accounts WHERE id = ? AND user_id = ?",
            (account_id, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")

    updates: dict = {}
    client_sync = None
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
        access_token = _pop_access_token(cred)
        if row["auth_channel"] == "rt":
            meta = body.local_account_meta
            if meta is None:
                # 粘贴的可能是另一个账号的令牌，归属不一致时丢弃旧资料，切号时会重新查询
                kept = _load_credential(row, settings).get("local_account_meta")
                if token_subject(cred["rt"]) in (None, _meta_uid(kept)):
                    meta = kept
            if meta:
                cred["local_account_meta"] = meta
            if body.local_account_meta and access_token:
                client_sync = {"accessToken": access_token, "refreshToken": str(cred.get("rt") or "")}
        updates["credential_enc"] = encrypt_json(cred, settings.secret_key)
        updates["credential_masked"] = mask_credential_summary(row["auth_channel"], cred)
        updates["health_status"] = "healthy"
        updates["error_notified"] = 0
        updates["last_error"] = None
        updates["snapshot_json"] = json.dumps(snapshot, ensure_ascii=False)
        t_auto = bool(updates.get("travel_auto", row["travel_auto"]))
        updates["next_travel_check_at"] = compute_next_travel_check(t_auto, snapshot)
    elif body.local_account_meta is not None and row["auth_channel"] == "rt":
        cred = {**_load_credential(row, settings), "local_account_meta": body.local_account_meta}
        updates["credential_enc"] = encrypt_json(cred, settings.secret_key)

    if body.raw_credential is None and body.travel_auto is not None:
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
    return _account_payload(fresh, settings, client_sync=client_sync)


def _expires_at_ms(now_ms: int, seconds: Any) -> int | None:
    return now_ms + int(seconds) * 1000 if isinstance(seconds, (int, float)) else None


@router.post("/api/accounts/{account_id}/desktop-auth-bundle")
async def desktop_auth_bundle(
    account_id: int,
    response: Response,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    """刷新 RT 并返回可写入本机客户端 .info 的认证包。响应含明文令牌，严禁写入任何日志。"""
    response.headers["Cache-Control"] = "no-store"
    # 与签到任务共用同一把锁，避免两边同时刷新导致刚轮换的 RT 被旧值覆盖
    async with account_lock(account_id):
        with get_conn(settings.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM wb_accounts WHERE id = ? AND user_id = ?",
                (account_id, user["id"]),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
        if row["auth_channel"] != "rt":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="网页会话账号没有 Refresh Token，不支持切换到本机客户端",
            )

        try:
            cred = decrypt_json(row["credential_enc"], settings.secret_key)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        try:
            tokens = await asyncio.to_thread(exchange_refresh_token_full, str(cred.get("rt") or ""))
        except AuthExpiredError as exc:
            with get_conn(settings.db_path) as conn:
                conn.execute(
                    "UPDATE wb_accounts SET health_status = 'auth_expired', last_error = ?, "
                    "updated_at = datetime('now') WHERE id = ?",
                    (str(exc), account_id),
                )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

        def save_credential() -> None:
            with get_conn(settings.db_path) as conn:
                conn.execute(
                    "UPDATE wb_accounts SET credential_enc = ?, credential_masked = ? WHERE id = ?",
                    (encrypt_json(cred, settings.secret_key), mask_credential_summary("rt", cred), account_id),
                )

        # 旧 RT 可能已随轮换失效，必须先落库再做后续查询
        if tokens["rotated"]:
            cred["rt"] = tokens["refreshToken"]
            save_credential()

        # 账号资料必须与令牌同属一个 uid，否则客户端会显示成另一个人
        uid = token_subject(tokens["accessToken"])
        meta = cred.get("local_account_meta")
        if not _meta_uid(meta) or (uid and _meta_uid(meta) != uid):
            meta = await asyncio.to_thread(
                fetch_local_account_meta, tokens["accessToken"], tokens["domain"]
            )
            if meta:
                cred["local_account_meta"] = meta
                save_credential()
            elif uid:
                # 官方资料查询失败时的最小可用资料，不落库，下次切号会重新查询
                meta = {
                    "account": {
                        "uid": uid,
                        "nickname": row["alias"],
                        "type": "personal",
                        "lastLogin": True,
                        "pluginEnabled": True,
                    }
                }

    now_ms = int(time.time() * 1000)
    meta = meta or {}
    return {
        "account_id": account_id,
        "alias": row["alias"],
        "auth": {
            "accessToken": tokens["accessToken"],
            "refreshToken": tokens["refreshToken"],
            "expiresIn": tokens["expiresIn"],
            "refreshExpiresIn": tokens["refreshExpiresIn"],
            "tokenType": tokens["tokenType"],
            "sessionState": tokens["sessionState"],
            "domain": tokens["domain"],
            "lastRefreshTime": now_ms,
            "expiresAt": _expires_at_ms(now_ms, tokens["expiresIn"]),
            "refreshExpiresAt": _expires_at_ms(now_ms, tokens["refreshExpiresIn"]),
        },
        "account": meta.get("account"),
        "accounts": meta.get("accounts"),
        "all_accounts": meta.get("all_accounts"),
    }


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
