from __future__ import annotations

import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..config import Settings
from ..crypto import create_jwt, hash_password, verify_password
from ..db import get_conn
from ..deps import get_app_settings, get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


class RegisterReq(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=8, max_length=128)
    invite_code: str | None = None


class LoginReq(BaseModel):
    username: str
    password: str


class ChangePasswordReq(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=8, max_length=128)


@router.get("/bootstrap-status")
def bootstrap_status(request: Request):
    settings: Settings = request.app.state.settings
    with get_conn(settings.db_path) as conn:
        cnt = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
    return {"initialized": cnt > 0}


@router.post("/register")
def register(body: RegisterReq, settings: Settings = Depends(get_app_settings)):
    username = body.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名须为 3-32 位字母、数字、下划线、点或短横线",
        )

    pw_hash = hash_password(body.password)
    now_ts = int(time.time())

    with get_conn(settings.db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        user_count = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
        existing = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if existing is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名已存在")

        if user_count == 0:
            role = "admin"
            invite_id = None
        else:
            code = (body.invite_code or "").strip()
            if not code:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前系统仅限邀请码注册")
            invite = conn.execute("SELECT * FROM invite_codes WHERE code = ?", (code,)).fetchone()
            if invite is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="邀请码无效")
            if invite["used_by"] is not None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="邀请码已被使用")
            if invite["expires_at"] is not None and int(invite["expires_at"]) < now_ts:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="邀请码已过期")
            role = "member"
            invite_id = invite["id"]

        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, is_active) VALUES (?, ?, ?, 1)",
            (username, pw_hash, role),
        )
        new_user_id = cur.lastrowid

        if invite_id is not None:
            conn.execute(
                "UPDATE invite_codes SET used_by = ?, used_at = datetime('now') WHERE id = ?",
                (new_user_id, invite_id),
            )

    token = create_jwt(new_user_id, username, role, settings.secret_key, settings.jwt_expire_hours)
    return {
        "token": token,
        "user": {"id": new_user_id, "username": username, "role": role},
    }


@router.post("/login")
def login(body: LoginReq, settings: Settings = Depends(get_app_settings)):
    username = body.username.strip()
    with get_conn(settings.db_path) as conn:
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    if not user["is_active"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="账号已被管理员停用")

    token = create_jwt(
        user["id"], user["username"], user["role"], settings.secret_key, settings.jwt_expire_hours
    )
    return {
        "token": token,
        "user": {"id": user["id"], "username": user["username"], "role": user["role"]},
    }


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "daily_checkin_time": user["daily_checkin_time"],
    }


@router.put("/password")
def change_password(
    body: ChangePasswordReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    if not verify_password(body.old_password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="旧密码错误")
    new_hash = hash_password(body.new_password)
    with get_conn(settings.db_path) as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user["id"]))
    return {"ok": True}
