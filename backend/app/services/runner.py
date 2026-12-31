from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ..config import Settings
from ..crypto import decrypt_json, encrypt_json
from ..db import get_conn, trim_account_logs
from ..notifier import push_send
from ..wb_protocol import (
    AuthExpiredError,
    execute_account_actions,
    mask_credential_summary,
)

logger = logging.getLogger(__name__)
_account_locks: dict[int, asyncio.Lock] = {}


class AccountBusyError(RuntimeError):
    pass


def account_lock(account_id: int) -> asyncio.Lock:
    lock = _account_locks.get(account_id)
    if lock is None:
        lock = asyncio.Lock()
        _account_locks[account_id] = lock
    return lock


def compute_next_travel_check(travel_auto: bool, snapshot: dict[str, Any]) -> int | None:
    if not travel_auto:
        return None
    travel = snapshot.get("travel") or {}
    if not travel.get("available"):
        return None
    state = travel.get("state")
    if state == "traveling":
        arrive_at = travel.get("arrive_at")
        if isinstance(arrive_at, int) and arrive_at > 0:
            return arrive_at + 15
        return int(time.time()) + 1800
    if state == "arrived":
        return int(time.time()) + 30
    return None


def _resolve_snapshot_date(
    snap: dict[str, Any],
    tz: str = "Asia/Shanghai",
    updated_at: str | None = None,
) -> str | None:
    snap_date = snap.get("snapshot_date")
    if isinstance(snap_date, str) and len(snap_date) >= 10:
        return snap_date[:10]

    tz_info = ZoneInfo(tz)
    travel = snap.get("travel")
    if isinstance(travel, dict):
        server_now = travel.get("server_now")
        if isinstance(server_now, (int, float)) and server_now > 0:
            try:
                return datetime.fromtimestamp(server_now, tz=tz_info).strftime("%Y-%m-%d")
            except Exception:
                pass

    if isinstance(updated_at, str) and updated_at.strip():
        raw = updated_at.strip().replace("T", " ").rstrip("Z")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
            try:
                dt = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
                return dt.astimezone(tz_info).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return None


def normalize_snapshot_for_today(
    snap: dict[str, Any] | None,
    *,
    tz: str = "Asia/Shanghai",
    last_checkin_date: str | None = None,
    updated_at: str | None = None,
) -> dict[str, Any] | None:
    if not isinstance(snap, dict):
        return None

    today_str = datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%d")
    snap_date = _resolve_snapshot_date(snap, tz=tz, updated_at=updated_at)
    is_stale_day = snap_date is not None and snap_date != today_str

    out = dict(snap)
    if out.get("today_checked_in"):
        if is_stale_day or (last_checkin_date and last_checkin_date != today_str):
            out["today_checked_in"] = False
            out["today_credit"] = None

    travel = out.get("travel")
    if isinstance(travel, dict) and is_stale_day and travel.get("daily_limit_reached"):
        travel_copy = dict(travel)
        travel_copy["daily_limit_reached"] = False
        out["travel"] = travel_copy

    return out


def serialize_account_row(row: Any, tz: str = "Asia/Shanghai") -> dict[str, Any]:
    snap = None
    if row["snapshot_json"]:
        try:
            snap = json.loads(row["snapshot_json"])
        except Exception:
            snap = None
    snap = normalize_snapshot_for_today(
        snap,
        tz=tz,
        last_checkin_date=row["last_checkin_date"],
        updated_at=row["updated_at"],
    )
    return {
        "id": row["id"],
        "alias": row["alias"],
        "group_tag": row["group_tag"],
        "auth_channel": row["auth_channel"],
        "credential_masked": row["credential_masked"],
        "enabled": bool(row["enabled"]),
        "travel_auto": bool(row["travel_auto"]),
        "preferred_location_id": row["preferred_location_id"],
        "health_status": row["health_status"],
        "last_error": row["last_error"],
        "snapshot": snap,
        "next_travel_check_at": row["next_travel_check_at"],
        "last_checkin_date": row["last_checkin_date"],
        "updated_at": row["updated_at"],
    }


async def run_account(
    settings: Settings,
    account_id: int,
    action: str,
    trigger_source: str = "manual",
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    lock = account_lock(account_id)
    if lock.locked():
        raise AccountBusyError("该账号当前有任务正在执行，请稍后再试")

    async with lock:
        with get_conn(settings.db_path) as conn:
            acc = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (account_id,)).fetchone()
            if acc is None:
                raise KeyError("账号不存在")
            user = conn.execute("SELECT * FROM users WHERE id = ?", (acc["user_id"],)).fetchone()
            if user is None:
                raise KeyError("所属用户不存在")
            acc_d = dict(acc)
            user_d = dict(user)

        cred = decrypt_json(acc_d["credential_enc"], settings.secret_key)
        today_str = datetime.now(ZoneInfo(settings.tz)).strftime("%Y-%m-%d")

        try:
            outcome = await asyncio.to_thread(
                execute_account_actions,
                acc_d["auth_channel"],
                cred,
                action,
                bool(acc_d["travel_auto"]),
                acc_d["preferred_location_id"],
                settings.tz,
                http_client,
            )
            snapshot = outcome["snapshot"]
            results = outcome["results"]
            rotated_cred = outcome["rotated_cred"]
            next_travel = compute_next_travel_check(bool(acc_d["travel_auto"]), snapshot)

            new_cred_enc = acc_d["credential_enc"]
            new_masked = acc_d["credential_masked"]
            if rotated_cred:
                new_cred_enc = encrypt_json(rotated_cred, settings.secret_key)
                new_masked = mask_credential_summary(acc_d["auth_channel"], rotated_cred)

            last_checkin = today_str if snapshot.get("today_checked_in") else acc_d["last_checkin_date"]

            with get_conn(settings.db_path) as conn:
                conn.execute(
                    """
                    UPDATE wb_accounts
                    SET credential_enc = ?,
                        credential_masked = ?,
                        health_status = 'healthy',
                        error_notified = 0,
                        last_error = NULL,
                        snapshot_json = ?,
                        next_travel_check_at = ?,
                        last_checkin_date = ?,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        new_cred_enc,
                        new_masked,
                        json.dumps(snapshot, ensure_ascii=False),
                        next_travel,
                        last_checkin,
                        account_id,
                    ),
                )
                for res in results:
                    conn.execute(
                        """
                        INSERT INTO task_logs
                            (user_id, account_id, trigger_source, task_type, result_status, points_delta, message)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            acc_d["user_id"],
                            account_id,
                            trigger_source,
                            res["task_type"],
                            res["result_status"],
                            res["points_delta"],
                            res["message"],
                        ),
                    )
                trim_account_logs(conn, account_id, keep=200)
                updated_row = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (account_id,)).fetchone()

            return {
                "account": serialize_account_row(updated_row, tz=settings.tz),
                "results": results,
            }

        except AuthExpiredError as exc:
            err_msg = str(exc)
            should_alert = bool(user_d.get("notify_on_error")) and not bool(acc_d.get("error_notified"))
            task_type = "checkin" if action in ("checkin", "all") else ("travel" if action == "travel" else "refresh")

            with get_conn(settings.db_path) as conn:
                conn.execute(
                    """
                    UPDATE wb_accounts
                    SET health_status = 'auth_expired',
                        last_error = ?,
                        error_notified = CASE WHEN ? THEN 1 ELSE error_notified END,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (err_msg, 1 if should_alert else 0, account_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_logs
                        (user_id, account_id, trigger_source, task_type, result_status, points_delta, message)
                    VALUES (?, ?, ?, ?, 'failed', NULL, ?)
                    """,
                    (acc_d["user_id"], account_id, trigger_source, task_type, err_msg),
                )
                trim_account_logs(conn, account_id, keep=200)
                updated_row = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (account_id,)).fetchone()

            if should_alert and user_d.get("push_config_enc"):
                try:
                    push_cfg = decrypt_json(user_d["push_config_enc"], settings.secret_key)
                    title = f"WorkBuddy 账号凭据失效告警：{acc_d['alias']}"
                    body = (
                        f"账号【{acc_d['alias']}】（通道：{acc_d['auth_channel']}）鉴权已失效：\n\n"
                        f"> {err_msg}\n\n"
                        f"请登录面板重新更新该账号凭据。"
                    )
                    await asyncio.to_thread(push_send, title, body, push_cfg, None, 10.0, http_client)
                except Exception as push_exc:
                    logger.warning(
                        "Failed to send auth_expired alert for user_id=%s account_id=%s: %s",
                        acc_d["user_id"],
                        account_id,
                        push_exc,
                    )

            return {
                "account": serialize_account_row(updated_row, tz=settings.tz),
                "results": [
                    {
                        "task_type": task_type,
                        "result_status": "failed",
                        "points_delta": None,
                        "message": err_msg,
                    }
                ],
            }

        except Exception as exc:
            err_msg = str(exc)[:300]
            task_type = "checkin" if action in ("checkin", "all") else ("travel" if action == "travel" else "refresh")
            with get_conn(settings.db_path) as conn:
                conn.execute(
                    """
                    UPDATE wb_accounts
                    SET health_status = 'error',
                        last_error = ?,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (err_msg, account_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_logs
                        (user_id, account_id, trigger_source, task_type, result_status, points_delta, message)
                    VALUES (?, ?, ?, ?, 'failed', NULL, ?)
                    """,
                    (acc_d["user_id"], account_id, trigger_source, task_type, err_msg),
                )
                trim_account_logs(conn, account_id, keep=200)
                updated_row = conn.execute("SELECT * FROM wb_accounts WHERE id = ?", (account_id,)).fetchone()

            return {
                "account": serialize_account_row(updated_row, tz=settings.tz),
                "results": [
                    {
                        "task_type": task_type,
                        "result_status": "failed",
                        "points_delta": None,
                        "message": err_msg,
                    }
                ],
            }
