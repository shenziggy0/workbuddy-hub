from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.crypto import decrypt_json, encrypt_json
from app.db import init_db
from app.main import create_app
from app.services.runner import run_account
from app.wb_protocol import parse_web_candidates


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        db_path=data_dir / "workbuddy.db",
        secret_key="test-secret-key-for-unit-tests-only",
        jwt_expire_hours=24,
        scheduler_enabled=False,
        scheduler_poll_seconds=30,
        frontend_dist_dir=tmp_path / "no-dist",
        tz="Asia/Shanghai",
    )


def test_bootstrap_admin_invite_and_tenant_isolation(tmp_path: Path):
    cfg = _make_settings(tmp_path)
    app = create_app(cfg)
    with TestClient(app) as client:
        assert client.get("/api/auth/bootstrap-status").json() == {"initialized": False}

        # 首个注册成为超级管理员
        r1 = client.post("/api/auth/register", json={"username": "admin1", "password": "password123"})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["user"]["role"] == "admin"
        admin_hdr = {"Authorization": f"Bearer {d1['token']}"}

        # 第二个无邀请码注册被拒绝
        r2 = client.post("/api/auth/register", json={"username": "member1", "password": "password123"})
        assert r2.status_code == 403

        # 管理员生成邀请码 -> 成员注册成功 -> 复用邀请码失败
        inv = client.post("/api/admin/invites", headers=admin_hdr, json={"count": 1, "expires_in_hours": 24})
        assert inv.status_code == 200
        code = inv.json()["codes"][0]

        r3 = client.post(
            "/api/auth/register",
            json={"username": "member1", "password": "password123", "invite_code": code},
        )
        assert r3.status_code == 200
        assert r3.json()["user"]["role"] == "member"
        member_hdr = {"Authorization": f"Bearer {r3.json()['token']}"}

        r4 = client.post(
            "/api/auth/register",
            json={"username": "member2", "password": "password123", "invite_code": code},
        )
        assert r4.status_code == 400

        # 直接写入两个用户各自的账号以验证租户隔离（避免外部网络调用）
        with sqlite3.connect(cfg.db_path) as conn:
            enc_a = encrypt_json({"rt": "a.b.c"}, cfg.secret_key)
            enc_b = encrypt_json({"rt": "d.e.f"}, cfg.secret_key)
            conn.execute(
                "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked) VALUES (1, 'A账号', 'rt', ?, 'rt(a...c)')",
                (enc_a,),
            )
            conn.execute(
                "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked) VALUES (2, 'B账号', 'rt', ?, 'rt(d...f)')",
                (enc_b,),
            )

        assert len(client.get("/api/accounts", headers=admin_hdr).json()["items"]) == 1
        assert client.get("/api/accounts/2/logs", headers=admin_hdr).status_code == 404
        assert client.delete("/api/accounts/1", headers=member_hdr).status_code == 404

        # 管理员全员账号视角可查看所有成员托管账号，但严禁暴露凭据；普通成员无权访问
        assert client.get("/api/admin/accounts", headers=member_hdr).status_code == 403
        all_accs = client.get("/api/admin/accounts", headers=admin_hdr).json()["items"]
        assert len(all_accs) == 2
        assert {a["alias"] for a in all_accs} == {"A账号", "B账号"}
        assert "credential_enc" not in json.dumps(all_accs)
        assert "a.b.c" not in json.dumps(all_accs)
        assert "d.e.f" not in json.dumps(all_accs)

        # 管理员统计接口只含聚合计数，不含凭据或账号详情
        users_resp = client.get("/api/admin/users", headers=admin_hdr).json()["items"]
        assert len(users_resp) == 2
        assert "credential_enc" not in json.dumps(users_resp)


def test_encryption_web_parse_and_rt_rotation(tmp_path: Path):
    asyncio.run(_async_test_encryption_web_parse_and_rt_rotation(tmp_path))


async def _async_test_encryption_web_parse_and_rt_rotation(tmp_path: Path):
    cfg = _make_settings(tmp_path)
    init_db(cfg.db_path)

    # 验证 WBAUTH1 与 cURL 解析保留原始 User-Agent
    payload = {"v": 1, "mode": "cookie", "value": "session=abc123", "ua": "CustomWB-UA/9.9", "domain": "https://www.workbuddy.cn"}
    b64 = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    cands_code = parse_web_candidates("WBAUTH1:" + b64)
    assert cands_code[0]["user_agent"] == "CustomWB-UA/9.9"
    assert cands_code[0]["mode"] == "cookie"

    curl_text = "curl 'https://www.codebuddy.cn/v2/billing/meter/checkin-activity-status' -H 'User-Agent: CurlCustomUA/1.0' -H 'Cookie: session=xyz'"
    cands_curl = parse_web_candidates(curl_text)
    assert cands_curl[0]["user_agent"] == "CurlCustomUA/1.0"
    assert cands_curl[0]["value"] == "session=xyz"

    rt_initial = "eyJhbGciOiJIUzI1NiJ9." + ("a" * 40) + ".sig1"
    rt_rotated = "eyJhbGciOiJIUzI1NiJ9." + ("b" * 40) + ".sig2"

    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role, is_active) VALUES ('u1', 'h', 'admin', 1)"
        )
        conn.execute(
            "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked) VALUES (1, 'RT号', 'rt', ?, 'rt(***)')",
            (encrypt_json({"rt": rt_initial}, cfg.secret_key),),
        )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/plugin/auth/token/refresh":
            return httpx.Response(200, json={"code": 0, "data": {"accessToken": "at-1", "refreshToken": rt_rotated}})
        if request.url.path == "/v2/billing/meter/checkin-activity-status":
            return httpx.Response(200, json={"code": 0, "data": {"total_credits": 3300, "streak_days": 5, "today_checked_in": True, "checkin_dates": []}})
        if request.url.path == "/billing/meter/get-user-resource-summary":
            return httpx.Response(200, json={"code": 0, "data": {"TotalCredits": "208.83000099", "SubscriptionPackageName": "体验版"}})
        if request.url.path == "/billing/meter/get-user-resource-free-packages":
            exp_in_24h = int(time.time()) + 24 * 3600
            exp_in_72h = int(time.time()) + 72 * 3600
            exp_far = int(time.time()) + 365 * 24 * 3600
            return httpx.Response(200, json={"code": 0, "data": {"Accounts": [
                {"PackageCode": "TCACA_code_007_nzdH5h4Nl0", "PackageName": "活动积分包", "DeductionEndTime": str(exp_in_24h), "CycleCapacityRemainPrecise": "45"},
                {"PackageCode": "TCACA_code_008_cfWoLwvjU4", "PackageName": "体验版月包", "CycleEndTime": str(exp_in_24h), "DeductionEndTime": str(exp_far), "CycleCapacityRemainPrecise": "100.5"},
                {"PackageCode": "TCACA_code_030_BjSt89qTvr", "PackageName": "远期奖励包", "CycleEndTime": str(exp_in_72h), "DeductionEndTime": str(exp_in_72h), "CycleCapacityRemainPrecise": "200"},
            ]}})
        if request.url.path == "/billing/meter/get-user-resource-paid-packages":
            return httpx.Response(200, json={"code": 0, "data": {"Accounts": []}})
        if request.url.path == "/activity/growth/buddy/travel/status":
            return httpx.Response(200, json={"code": 0, "data": {"state": "idle", "daily_limit_reached": True}})
        return httpx.Response(200, json={"code": 0, "data": {}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_cli:
        out = await run_account(cfg, 1, action="refresh", trigger_source="manual", http_client=mock_cli)

    assert out["account"]["health_status"] == "healthy"
    assert out["account"]["snapshot"]["available_credits"] == 208.83
    assert out["account"]["snapshot"]["total_credits"] == 208.83
    assert out["account"]["snapshot"]["checkin_total_credits"] == 3300
    assert out["account"]["snapshot"]["expiring_48h_credits"] == 145.5
    assert len(out["account"]["snapshot"]["expiring_48h_details"]) == 2
    with sqlite3.connect(cfg.db_path) as conn:
        raw_enc = conn.execute("SELECT credential_enc FROM wb_accounts WHERE id = 1").fetchone()[0]
    assert rt_rotated not in raw_enc
    assert decrypt_json(raw_enc, cfg.secret_key)["rt"] == rt_rotated


def test_idempotent_checkin_and_travel_loop(tmp_path: Path):
    asyncio.run(_async_test_idempotent_checkin_and_travel_loop(tmp_path))


async def _async_test_idempotent_checkin_and_travel_loop(tmp_path: Path):
    cfg = _make_settings(tmp_path)
    init_db(cfg.db_path)
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("INSERT INTO users (username, password_hash, role, is_active) VALUES ('u1', 'h', 'admin', 1)")
        conn.execute(
            "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked, travel_auto) VALUES (1, '测试号', 'web', ?, 'cookie(10)', 1)",
            (encrypt_json({"mode": "cookie", "value": "session=ok", "user_agent": "UA-Test", "domain": "https://www.workbuddy.cn"}, cfg.secret_key),),
        )

    state = {"checked": False, "travel_state": "arrived", "daily_limit": False, "depart_calls": 0, "checkin_calls": 0}
    target_arrive = int(time.time()) + 7200

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("User-Agent") == "UA-Test"
        p = request.url.path
        if p == "/v2/billing/meter/checkin-activity-status":
            return httpx.Response(200, json={"code": 0, "data": {"total_credits": 100, "streak_days": 3, "today_checked_in": state["checked"], "today_credit": 10, "checkin_dates": []}})
        if p == "/v2/billing/meter/daily-checkin":
            state["checkin_calls"] += 1
            if state["checked"]:
                return httpx.Response(400, json={"code": 10001, "msg": "今天已签到"})
            state["checked"] = True
            return httpx.Response(200, json={"code": 0, "msg": "签到成功", "data": {}})
        if p == "/activity/growth/buddy/travel/status":
            return httpx.Response(200, json={"code": 0, "data": {"state": state["travel_state"], "reward_credit": 8 if state["travel_state"] == "arrived" else 0, "arrive_at": target_arrive if state["travel_state"] == "traveling" else None, "server_now": int(time.time()), "daily_limit_reached": state["daily_limit"]}})
        if p == "/activity/growth/buddy/travel/config":
            return httpx.Response(200, json={"code": 0, "data": {"locations": [{"id": 1, "name": "咖啡馆"}]}})
        if p == "/activity/growth/buddy/travel/claim":
            state["travel_state"] = "idle"
            return httpx.Response(200, json={"code": 0, "data": {"state": "idle", "reward_credit": 8}})
        if p == "/activity/growth/buddy/travel/depart":
            state["depart_calls"] += 1
            state["travel_state"] = "traveling"
            return httpx.Response(200, json={"code": 0, "data": {"state": "traveling", "location": {"id": 1, "name": "咖啡馆"}, "arrive_at": target_arrive}})
        return httpx.Response(200, json={"code": 0, "data": {}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_cli:
        out1 = await run_account(cfg, 1, action="all", trigger_source="manual", http_client=mock_cli)
        assert state["checkin_calls"] == 1
        assert state["depart_calls"] == 1
        assert out1["account"]["next_travel_check_at"] == target_arrive + 15

        # 场景 B: 已签到且达到每日上限，不应再次调用 depart 或签到写接口
        state["travel_state"] = "idle"
        state["daily_limit"] = True
        out2 = await run_account(cfg, 1, action="all", trigger_source="schedule", http_client=mock_cli)
        assert state["checkin_calls"] == 1
        assert state["depart_calls"] == 1
        assert out2["results"][0]["result_status"] == "skipped"
        assert "上限" in out2["results"][1]["message"]


def test_auth_expired_marks_status_and_alerts_once(tmp_path: Path):
    asyncio.run(_async_test_auth_expired_marks_status_and_alerts_once(tmp_path))


async def _async_test_auth_expired_marks_status_and_alerts_once(tmp_path: Path):
    cfg = _make_settings(tmp_path)
    init_db(cfg.db_path)
    push_cfg = {"webhook": {"enabled": True, "url": "https://push.local/hook"}}
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role, is_active, notify_on_error, push_config_enc) VALUES ('u1', 'h', 'admin', 1, 1, ?)",
            (encrypt_json(push_cfg, cfg.secret_key),),
        )
        conn.execute(
            "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked) VALUES (1, '失效号', 'rt', ?, 'rt(***)')",
            (encrypt_json({"rt": "expired.rt.token"}, cfg.secret_key),),
        )

    sent_alerts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "push.local":
            sent_alerts.append(json.loads(request.content.decode()))
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/v2/plugin/auth/token/refresh":
            return httpx.Response(401, json={"code": 401, "msg": "refresh token expired"})
        return httpx.Response(401, json={})

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_cli:
        out1 = await run_account(cfg, 1, action="checkin", trigger_source="schedule", http_client=mock_cli)
        out2 = await run_account(cfg, 1, action="checkin", trigger_source="schedule", http_client=mock_cli)

    assert out1["account"]["health_status"] == "auth_expired"
    assert out2["account"]["health_status"] == "auth_expired"
    assert len(sent_alerts) == 1
    assert "expired.rt.token" not in json.dumps(sent_alerts)


def test_webhook_multiline_template_and_rt_5xx_not_auth_expired(tmp_path: Path):
    asyncio.run(_async_test_webhook_multiline_and_5xx(tmp_path))


async def _async_test_webhook_multiline_and_5xx(tmp_path: Path):
    from app.notifier import _build_request, push_send

    # 1. 多行正文与引号在自定义 Webhook JSON 模板中应正确转义不崩溃
    url, payload = _build_request(
        "webhook",
        {"url": "https://hook.local/test", "payload_template": '{"title":"{title}","content":"{content}"}'},
        '标题"测试"',
        "第一行\n第二行\n第三行",
    )
    assert url == "https://hook.local/test"
    assert payload == {"title": '标题"测试"', "content": "第一行\n第二行\n第三行"}

    # 1b. 企业微信 markdown 报文结构与 errcode != 0 失败判定
    _, wecom_payload = _build_request("wecom", {"webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k"}, "标题", "正文")
    assert wecom_payload["msgtype"] == "markdown"
    assert "markdown" in wecom_payload and "正文" in wecom_payload["markdown"]["content"]
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"errcode": 44004, "errmsg": "empty content"}))) as err_cli:
        wecom_res = push_send("标题", "正文", {"wecom": {"enabled": True, "webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k"}}, ["wecom"], client=err_cli)
    assert wecom_res[0]["status"] == "failed"

    # 1c. 飞书加签应写入 body 顶层 timestamp/sign，而非 URL query
    fs_url, fs_payload = _build_request(
        "feishu",
        {"webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/abc", "secret": "my-secret"},
        "标题",
        "正文",
    )
    assert fs_url == "https://open.feishu.cn/open-apis/bot/v2/hook/abc"
    assert "timestamp" in fs_payload and "sign" in fs_payload

    # 2. RT 刷新遇到 502 不应误判为 auth_expired
    cfg = _make_settings(tmp_path)
    init_db(cfg.db_path)
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("INSERT INTO users (username, password_hash, role, is_active) VALUES ('u1', 'h', 'admin', 1)")
        conn.execute(
            "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked) VALUES (1, '临时502号', 'rt', ?, 'rt(***)')",
            (encrypt_json({"rt": "eyJ.aaa.bbb"}, cfg.secret_key),),
        )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"msg": "Bad Gateway"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_cli:
        out = await run_account(cfg, 1, action="checkin", trigger_source="schedule", http_client=mock_cli)
    assert out["account"]["health_status"] == "error"


def test_scheduler_tick_idempotent_daily_and_oauth_poll(tmp_path: Path, monkeypatch):
    asyncio.run(_async_test_scheduler_and_oauth(tmp_path, monkeypatch))


async def _async_test_scheduler_and_oauth(tmp_path: Path, monkeypatch):
    from app.scheduler import run_scheduler_tick
    from app.routers import accounts as accounts_router

    cfg = _make_settings(tmp_path)
    init_db(cfg.db_path)
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role, is_active, daily_checkin_time) VALUES ('u1', 'h', 'admin', 1, '00:00')"
        )
        conn.execute(
            "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked, health_status, next_travel_check_at) VALUES (1, '调度号', 'web', ?, 'cookie(5)', 'healthy', ?)",
            (encrypt_json({"mode": "cookie", "value": "session=1", "user_agent": "UA", "domain": "https://www.workbuddy.cn"}, cfg.secret_key), int(time.time()) - 10),
        )

    calls = {"checkin": 0, "claim": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/v2/billing/meter/checkin-activity-status":
            return httpx.Response(200, json={"code": 0, "data": {"total_credits": 100, "streak_days": 1, "today_checked_in": calls["checkin"] > 0, "checkin_dates": []}})
        if p == "/v2/billing/meter/daily-checkin":
            calls["checkin"] += 1
            return httpx.Response(200, json={"code": 0, "msg": "签到成功", "data": {}})
        if p == "/activity/growth/buddy/travel/status":
            st = "idle" if calls["claim"] > 0 else "arrived"
            return httpx.Response(200, json={"code": 0, "data": {"state": st, "reward_credit": 6, "daily_limit_reached": True}})
        if p == "/activity/growth/buddy/travel/claim":
            calls["claim"] += 1
            return httpx.Response(200, json={"code": 0, "data": {"state": "idle", "reward_credit": 6}})
        return httpx.Response(200, json={"code": 0, "data": {}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_cli:
        await run_scheduler_tick(cfg, jitter_daily=(0, 0), jitter_travel=(0, 0), http_client=mock_cli)
        await run_scheduler_tick(cfg, jitter_daily=(0, 0), jitter_travel=(0, 0), http_client=mock_cli)

    # 同一天连续巡检两次，每日签到和到点领取只触发一次
    assert calls["checkin"] == 1
    assert calls["claim"] == 1

    # OAuth 轮询 pending -> completed 自动入库
    app = create_app(cfg)
    poll_seq = iter([
        {"status": "pending"},
        {"status": "completed", "refresh_token": "eyJhbGciOiJIUzI1NiJ9." + ("x" * 45) + ".sig", "access_token": "at"},
    ])
    monkeypatch.setattr(accounts_router, "poll_plugin_oauth", lambda state: next(poll_seq))
    monkeypatch.setattr(
        accounts_router,
        "validate_and_probe",
        lambda ch, raw, tz="Asia/Shanghai": ({"rt": raw}, {"total_credits": 99, "available_credits": 99, "today_checked_in": False, "travel": {"available": False}}),
    )
    with TestClient(app) as client:
        # 使用已存在用户 u1 的 JWT 需先注册一个新场景或直接签发 token
        from app.crypto import create_jwt
        tok = create_jwt(1, "u1", "admin", cfg.secret_key, 24)
        hdr = {"Authorization": f"Bearer {tok}"}
        r_pending = client.post("/api/accounts/oauth/poll", headers=hdr, json={"state": "state-123456", "alias": "一键号"})
        assert r_pending.status_code == 200 and r_pending.json()["status"] == "pending"
        r_done = client.post("/api/accounts/oauth/poll", headers=hdr, json={"state": "state-123456", "alias": "一键号"})
        assert r_done.status_code == 200 and r_done.json()["status"] == "completed"
        assert r_done.json()["account"]["alias"] == "一键号"
        assert r_done.json()["account"]["auth_channel"] == "rt"


def test_stale_snapshot_resets_daily_status_after_midnight(tmp_path: Path):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from app.db import get_conn

    cfg = _make_settings(tmp_path)
    init_db(cfg.db_path)

    tz = ZoneInfo(cfg.tz)
    now_dt = datetime.now(tz)
    yesterday_dt = now_dt - timedelta(days=1)
    yesterday_str = yesterday_dt.strftime("%Y-%m-%d")
    yesterday_utc = yesterday_dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M:%S")
    today_str = now_dt.strftime("%Y-%m-%d")

    snap_with_date = {
        "snapshot_date": yesterday_str,
        "total_credits": 1122.76,
        "available_credits": 1122.76,
        "streak_days": 3,
        "today_checked_in": True,
        "today_credit": 10,
        "travel": {"available": True, "state": "idle", "daily_limit_reached": True},
    }
    legacy_snap_without_date = {
        "total_credits": 212.95,
        "available_credits": 212.95,
        "streak_days": 33,
        "today_checked_in": True,
        "today_credit": 10,
        "travel": {
            "available": True,
            "state": "idle",
            "server_now": int(yesterday_dt.timestamp()),
            "daily_limit_reached": True,
        },
    }
    today_snap = {
        "snapshot_date": today_str,
        "total_credits": 300,
        "available_credits": 300,
        "streak_days": 5,
        "today_checked_in": True,
        "today_credit": 20,
        "travel": {"available": True, "state": "idle", "daily_limit_reached": True},
    }

    with get_conn(cfg.db_path) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role, is_active) VALUES ('admin', 'x', 'admin', 1)"
        )
        for alias, snap, last_date, upd in [
            ("昨日新快照", snap_with_date, yesterday_str, yesterday_utc),
            ("昨日旧快照", legacy_snap_without_date, yesterday_str, yesterday_utc),
            ("今日快照", today_snap, today_str, now_dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M:%S")),
        ]:
            conn.execute(
                """
                INSERT INTO wb_accounts (
                    user_id, alias, group_tag, auth_channel, credential_enc, credential_masked,
                    enabled, travel_auto, health_status, snapshot_json, last_checkin_date, updated_at
                ) VALUES (1, ?, '', 'rt', 'enc', 'rt:****', 1, 1, 'healthy', ?, ?, ?)
                """,
                (alias, json.dumps(snap), last_date, upd),
            )

    from app.crypto import create_jwt
    tok = create_jwt(1, "admin", "admin", cfg.secret_key, 24)
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(create_app(cfg)) as client:
        summary = client.get("/api/dashboard/summary", headers=hdr).json()
        assert summary["total_accounts"] == 3
        assert summary["checked_in_today"] == 1
        assert summary["unchecked_today"] == 2

        items = {a["alias"]: a for a in client.get("/api/accounts", headers=hdr).json()["items"]}
        assert items["昨日新快照"]["snapshot"]["today_checked_in"] is False
        assert items["昨日新快照"]["snapshot"]["travel"]["daily_limit_reached"] is False
        assert items["昨日旧快照"]["snapshot"]["today_checked_in"] is False
        assert items["昨日旧快照"]["snapshot"]["travel"]["daily_limit_reached"] is False
        assert items["今日快照"]["snapshot"]["today_checked_in"] is True
        assert items["今日快照"]["snapshot"]["travel"]["daily_limit_reached"] is True

        admin_items = {a["alias"]: a for a in client.get("/api/admin/accounts", headers=hdr).json()["items"]}
        assert admin_items["昨日新快照"]["today_checked_in"] is False
        assert admin_items["昨日新快照"]["travel_text"] == "空闲"
        assert admin_items["昨日旧快照"]["today_checked_in"] is False
        assert admin_items["昨日旧快照"]["travel_text"] == "空闲"
        assert admin_items["今日快照"]["today_checked_in"] is True
        assert admin_items["今日快照"]["travel_text"] == "今日上限"
