from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .config import Settings
from .crypto import decrypt_json
from .db import get_conn
from .notifier import push_send
from .services.runner import run_account

logger = logging.getLogger(__name__)


def _format_user_summary(username: str, outcomes: list[tuple[str, dict[str, Any]]]) -> str:
    lines = [f"面板用户：{username}", f"执行账号数：{len(outcomes)}", ""]
    for alias, out in outcomes:
        acc = out.get("account") or {}
        snap = acc.get("snapshot") or {}
        credits = snap.get("total_credits", "-")
        streak = snap.get("streak_days", "-")
        res_msgs = "；".join(r.get("message", "") for r in out.get("results", []))
        lines.append(f"- **{alias}**：{res_msgs}（积分 {credits}，连签 {streak} 天）")
    return "\n".join(lines)


async def run_scheduler_tick(
    settings: Settings,
    jitter_daily: tuple[float, float] = (3.0, 12.0),
    jitter_travel: tuple[float, float] = (5.0, 20.0),
    http_client: httpx.Client | None = None,
) -> None:
    now_dt = datetime.now(ZoneInfo(settings.tz))
    today_str = now_dt.strftime("%Y-%m-%d")
    hhmm = now_dt.strftime("%H:%M")
    now_ts = int(time.time())

    # 1. 每日定时批量签到
    with get_conn(settings.db_path) as conn:
        due_users = conn.execute(
            """
            SELECT * FROM users
            WHERE is_active = 1
              AND daily_checkin_time <= ?
              AND (last_daily_batch_date IS NULL OR last_daily_batch_date != ?)
            """,
            (hhmm, today_str),
        ).fetchall()
        due_user_dicts = [dict(u) for u in due_users]
        for u in due_user_dicts:
            conn.execute(
                "UPDATE users SET last_daily_batch_date = ? WHERE id = ?",
                (today_str, u["id"]),
            )

    for u in due_user_dicts:
        with get_conn(settings.db_path) as conn:
            accs = conn.execute(
                """
                SELECT id, alias FROM wb_accounts
                WHERE user_id = ? AND enabled = 1 AND health_status != 'auth_expired'
                ORDER BY id ASC
                """,
                (u["id"],),
            ).fetchall()
        outcomes: list[tuple[str, dict[str, Any]]] = []
        for idx, acc in enumerate(accs):
            if idx > 0 and jitter_daily[1] > 0:
                await asyncio.sleep(random.uniform(*jitter_daily))
            try:
                out = await run_account(
                    settings,
                    acc["id"],
                    action="all",
                    trigger_source="schedule",
                    http_client=http_client,
                )
                outcomes.append((acc["alias"], out))
            except Exception as exc:
                logger.warning("Scheduled daily run failed for account_id=%s: %s", acc["id"], exc)
                continue

        if outcomes and u.get("notify_on_summary") and u.get("push_config_enc"):
            try:
                push_cfg = decrypt_json(u["push_config_enc"], settings.secret_key)
                title = f"WorkBuddy 每日签到汇总（{today_str}）"
                body = _format_user_summary(u["username"], outcomes)
                await asyncio.to_thread(push_send, title, body, push_cfg, None, 10.0, http_client)
            except Exception as exc:
                logger.warning("Daily summary push failed for user_id=%s: %s", u["id"], exc)

    # 2. 到点派猫猫旅行闭环巡检
    with get_conn(settings.db_path) as conn:
        due_travels = conn.execute(
            """
            SELECT a.id
            FROM wb_accounts a
            JOIN users u ON u.id = a.user_id
            WHERE u.is_active = 1
              AND a.enabled = 1
              AND a.travel_auto = 1
              AND a.health_status = 'healthy'
              AND a.next_travel_check_at IS NOT NULL
              AND a.next_travel_check_at <= ?
            ORDER BY a.next_travel_check_at ASC
            """,
            (now_ts,),
        ).fetchall()

    for idx, row in enumerate(due_travels):
        if jitter_travel[1] > 0:
            await asyncio.sleep(random.uniform(*jitter_travel))
        try:
            await run_account(
                settings,
                row["id"],
                action="travel",
                trigger_source="schedule",
                http_client=http_client,
            )
        except Exception as exc:
            logger.warning("Scheduled travel check failed for account_id=%s: %s", row["id"], exc)
            continue


async def scheduler_loop(settings: Settings) -> None:
    while True:
        try:
            await run_scheduler_tick(settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unhandled exception in scheduler_loop tick")
        await asyncio.sleep(settings.scheduler_poll_seconds)
