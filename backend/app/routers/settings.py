from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from ..config import Settings
from ..crypto import decrypt_json, encrypt_json
from ..db import get_conn
from ..deps import get_app_settings, get_current_user
from ..notifier import mask_push_channels, merge_push_channels, push_send

router = APIRouter(prefix="/api/settings", tags=["settings"])

TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class UpdateSettingsReq(BaseModel):
    daily_checkin_time: str
    notify_on_summary: bool
    notify_on_error: bool
    channels: dict[str, Any] = {}


class PushTestReq(BaseModel):
    channel: str | None = None


def _read_user_push_cfg(user: dict[str, Any], secret_key: str) -> dict[str, Any]:
    enc = user.get("push_config_enc")
    if not enc:
        return {}
    try:
        return decrypt_json(enc, secret_key)
    except Exception:
        return {}


@router.get("")
def get_settings_api(
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    raw_channels = _read_user_push_cfg(user, settings.secret_key)
    return {
        "daily_checkin_time": user["daily_checkin_time"],
        "notify_on_summary": bool(user["notify_on_summary"]),
        "notify_on_error": bool(user["notify_on_error"]),
        "channels": mask_push_channels(raw_channels),
    }


@router.put("")
def update_settings_api(
    body: UpdateSettingsReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    t = body.daily_checkin_time.strip()
    if not TIME_RE.match(t):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="每日签到时间格式非法，请使用 HH:MM（如 09:00）",
        )
    existing = _read_user_push_cfg(user, settings.secret_key)
    try:
        merged = merge_push_channels(existing, body.channels)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    enc = encrypt_json(merged, settings.secret_key)
    with get_conn(settings.db_path) as conn:
        conn.execute(
            """
            UPDATE users
            SET daily_checkin_time = ?,
                notify_on_summary = ?,
                notify_on_error = ?,
                push_config_enc = ?
            WHERE id = ?
            """,
            (
                t,
                1 if body.notify_on_summary else 0,
                1 if body.notify_on_error else 0,
                enc,
                user["id"],
            ),
        )
    return {
        "daily_checkin_time": t,
        "notify_on_summary": body.notify_on_summary,
        "notify_on_error": body.notify_on_error,
        "channels": mask_push_channels(merged),
    }


@router.post("/push-test")
async def test_push_api(
    body: PushTestReq,
    user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
):
    raw_channels = _read_user_push_cfg(user, settings.secret_key)
    targets = [body.channel] if body.channel else None
    if not targets:
        enabled_chs = [k for k, v in raw_channels.items() if isinstance(v, dict) and v.get("enabled")]
        if not enabled_chs:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未配置任何已启用的推送渠道")
        targets = enabled_chs

    title = "WorkBuddy 看板推送测试"
    content = f"面板用户【{user['username']}】推送通道测试成功。"
    results = await asyncio.to_thread(push_send, title, content, raw_channels, targets)
    return {"results": results}
