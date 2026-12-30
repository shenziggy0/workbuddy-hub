from __future__ import annotations

import json
import re
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..config import Settings
from ..crypto import hash_password
from ..db import get_conn
from ..deps import get_app_settings, require_admin
from ..services.runner import AccountBusyError, normalize_snapshot_for_today, run_account

router = APIRouter(prefix="/api/admin", tags=["admin"])

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


class CreateUserReq(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=8, max_length=128)
    role: Literal["member", "admin"] = "member"


class UpdateUserReq(BaseModel):
    is_active: bool | None = None
    reset_password: str | None = Field(default=None, min_length=8, max_length=128)


class CreateInvitesReq(BaseModel):
    expires_in_hours: int = Field(default=72, ge=1, le=720)
    count: int = Field(default=1, ge=1, le=20)


class AdminRunAccountReq(BaseModel):
    action: Literal["refresh", "checkin", "travel", "all"] = "refresh"


@router.get("/users")
def list_users(
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                u.id,
                u.username,
                u.role,
                u.is_active,
                u.created_at,
                COUNT(a.id) AS account_count,
                COALESCE(SUM(CASE WHEN a.health_status IN ('auth_expired', 'error') THEN 1 ELSE 0 END), 0) AS abnormal_count
            FROM users u
            LEFT JOIN wb_accounts a ON a.user_id = u.id
            GROUP BY u.id
            ORDER BY u.id ASC
            """
        ).fetchall()
    return {
        "items": [
            {
                "id": r["id"],
                "username": r["username"],
                "role": r["role"],
                "is_active": bool(r["is_active"]),
                "account_count": r["account_count"],
                "abnormal_count": r["abnormal_count"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.post("/users")
def create_user(
    body: CreateUserReq,
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    username = body.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名须为 3-32 位字母、数字、下划线、点或短横线",
        )
    pw_hash = hash_password(body.password)
    with get_conn(settings.db_path) as conn:
        exists = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名已存在")
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, is_active) VALUES (?, ?, ?, 1)",
            (username, pw_hash, body.role),
        )
        new_id = cur.lastrowid
    return {"id": new_id, "username": username, "role": body.role, "is_active": True}


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    body: UpdateUserReq,
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

        if body.is_active is False:
            if target["id"] == admin["id"]:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能停用当前登录的管理员账号")
            if target["role"] == "admin":
                active_admins = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
                ).fetchone()["cnt"]
                if active_admins <= 1:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能停用最后一个活跃管理员")

        if body.is_active is not None:
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if body.is_active else 0, user_id))
        if body.reset_password:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(body.reset_password), user_id),
            )
    return {"ok": True}


@router.get("/invites")
def list_invites(
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        rows = conn.execute(
            """
            SELECT i.id, i.code, i.expires_at, i.used_at, i.created_at, u.username AS used_by_username
            FROM invite_codes i
            LEFT JOIN users u ON u.id = i.used_by
            ORDER BY i.id DESC
            """
        ).fetchall()
    return {
        "items": [
            {
                "id": r["id"],
                "code": r["code"],
                "used_by_username": r["used_by_username"],
                "used_at": r["used_at"],
                "expires_at": r["expires_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.post("/invites")
def create_invites(
    body: CreateInvitesReq,
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    expires_at = int(time.time()) + body.expires_in_hours * 3600
    codes: list[str] = []
    with get_conn(settings.db_path) as conn:
        for _ in range(body.count):
            code = "WB-" + secrets.token_hex(6).upper()
            conn.execute(
                "INSERT INTO invite_codes (code, created_by, expires_at) VALUES (?, ?, ?)",
                (code, admin["id"], expires_at),
            )
            codes.append(code)
    return {"codes": codes}


@router.delete("/invites/{invite_id}")
def delete_invite(
    invite_id: int,
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        cur = conn.execute("DELETE FROM invite_codes WHERE id = ?", (invite_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="邀请码不存在")
    return {"ok": True}


@router.get("/accounts")
def list_all_accounts(
    user_id: int | None = Query(default=None),
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    """超管查看所有成员名下的托管账号运行状态（严禁返回任何凭据）。"""
    sql = """
        SELECT
            a.id, a.user_id, u.username AS owner_username,
            a.alias, a.group_tag, a.auth_channel, a.enabled, a.travel_auto,
            a.health_status, a.last_error, a.snapshot_json, a.last_checkin_date, a.updated_at
        FROM wb_accounts a
        JOIN users u ON u.id = a.user_id
    """
    params: list = []
    if user_id is not None:
        sql += " WHERE a.user_id = ?"
        params.append(user_id)
    sql += " ORDER BY a.user_id ASC, a.id DESC"

    with get_conn(settings.db_path) as conn:
        rows = conn.execute(sql, params).fetchall()

    items = []
    for r in rows:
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
        avail = None
        exp48 = None
        exp48_avail = False
        checked = False
        streak = None
        travel_text = "-"
        if isinstance(snap, dict):
            avail = snap.get("available_credits")
            if avail is None:
                avail = snap.get("total_credits")
            exp48 = snap.get("expiring_48h_credits")
            exp48_avail = bool(snap.get("expiring_48h_available"))
            checked = bool(snap.get("today_checked_in"))
            streak = snap.get("streak_days")
            tr = snap.get("travel") or {}
            if tr.get("available"):
                if tr.get("state") == "traveling":
                    travel_text = f"{tr.get('location_name') or '旅行中'} · {tr.get('remaining_text') or '进行中'}"
                elif tr.get("state") == "arrived":
                    travel_text = f"已到达 (+{tr.get('reward_credit') or '?'})"
                else:
                    travel_text = "今日上限" if tr.get("daily_limit_reached") else "空闲"

        items.append(
            {
                "id": r["id"],
                "user_id": r["user_id"],
                "owner_username": r["owner_username"],
                "alias": r["alias"],
                "group_tag": r["group_tag"],
                "auth_channel": r["auth_channel"],
                "enabled": bool(r["enabled"]),
                "health_status": r["health_status"],
                "last_error": r["last_error"],
                "today_checked_in": checked,
                "streak_days": streak,
                "available_credits": avail,
                "expiring_48h_available": exp48_avail,
                "expiring_48h_credits": exp48,
                "travel_text": travel_text,
                "updated_at": r["updated_at"],
            }
        )
    return {"items": items}


@router.post("/accounts/{account_id}/run")
async def admin_run_account(
    account_id: int,
    body: AdminRunAccountReq,
    admin: dict = Depends(require_admin),
    settings: Settings = Depends(get_app_settings),
):
    with get_conn(settings.db_path) as conn:
        row = conn.execute("SELECT id FROM wb_accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
    try:
        out = await run_account(settings, account_id, action=body.action, trigger_source="manual")
        return {"ok": True, "results": out["results"]}
    except AccountBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
