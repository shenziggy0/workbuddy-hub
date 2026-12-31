"""桌面端相关后端能力：本地免登边界、认证包权限隔离、RT 轮换落库。"""

from __future__ import annotations

import base64
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import wb_protocol
from app.crypto import create_jwt, decrypt_json, encrypt_json
from app.db import init_db
from app.main import create_app
from app.routers import accounts as accounts_router
from app.services.runner import run_account
from tests.test_core import _make_settings

LOOPBACK = {"base_url": "http://127.0.0.1", "client": ("127.0.0.1", 50000)}
UID = "uid-1"


def _jwt(sub: str, tail: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub, "n": "x" * 40}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{payload}.{tail}"


RT_OLD = _jwt(UID, "old")
RT_NEW = _jwt(UID, "new")
AT = _jwt(UID, "at")


def _seed(cfg, cred: dict, channel: str = "rt") -> None:
    init_db(cfg.db_path)
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('u1', 'h', 'admin')")
        conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('u2', 'h', 'member')")
        conn.execute(
            "INSERT INTO wb_accounts (user_id, alias, auth_channel, credential_enc, credential_masked) "
            "VALUES (1, '主号', ?, ?, 'old-mask')",
            (channel, encrypt_json(cred, cfg.secret_key)),
        )


def _stored_cred(cfg) -> dict:
    with sqlite3.connect(cfg.db_path) as conn:
        enc = conn.execute("SELECT credential_enc FROM wb_accounts WHERE id = 1").fetchone()[0]
    return decrypt_json(enc, cfg.secret_key)


def _hdr(cfg, user_id: int = 1) -> dict:
    return {"Authorization": f"Bearer {create_jwt(user_id, f'u{user_id}', 'admin', cfg.secret_key, 1)}"}


@pytest.fixture
def upstream(monkeypatch):
    """把协议层的 HTTP 客户端换成可编程的假上游。"""
    state = {"refresh_status": 200, "accounts_ok": True, "seen_rts": []}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == wb_protocol.REFRESH_PATH:
            state["seen_rts"].append(request.headers["X-Refresh-Token"])
            if state["refresh_status"] != 200:
                return httpx.Response(state["refresh_status"], json={"msg": "bad"})
            return httpx.Response(200, json={"code": 0, "data": {
                "accessToken": AT, "refreshToken": RT_NEW, "expiresIn": 3600,
                "refreshExpiresIn": 7200, "domain": "www.codebuddy.cn", "tokenType": "Bearer",
            }})
        if path == wb_protocol.ACCOUNTS_PATH:
            if not state["accounts_ok"]:
                return httpx.Response(500, json={})
            return httpx.Response(200, json={"code": 0, "data": {"accounts": [
                {"uid": UID, "nickname": "官方昵称", "lastLogin": True, "pluginEnabled": True},
            ]}})
        if path == wb_protocol.STATUS_PATH:
            return httpx.Response(200, json={"code": 0, "data": {"today_checked_in": True}})
        return httpx.Response(200, json={"code": 0, "data": {}})

    monkeypatch.setattr(
        wb_protocol, "_create_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )
    return state


def test_local_bootstrap_disabled_by_default(tmp_path: Path):
    with TestClient(create_app(_make_settings(tmp_path)), **LOOPBACK) as client:
        assert client.post("/api/auth/local-bootstrap").status_code == 404
        assert client.get("/api/auth/bootstrap-status").json() == {"initialized": False}


def test_local_bootstrap_only_for_loopback(tmp_path: Path):
    app = create_app(replace(_make_settings(tmp_path), local_auto_login=True))
    with TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.8", 50000)) as lan:
        assert lan.post("/api/auth/local-bootstrap").status_code == 403
    # 来源是本机、但 Host 是外部域名：DNS 重绑定场景
    with TestClient(app, base_url="http://evil.example", client=("127.0.0.1", 50000)) as rebind:
        assert rebind.post("/api/auth/local-bootstrap").status_code == 403

    with TestClient(app, **LOOPBACK) as client:
        first = client.post("/api/auth/local-bootstrap")
        assert first.status_code == 200
        assert first.json()["user"] == {"id": 1, "username": "local", "role": "admin"}
        # 重复调用不会新建用户
        assert client.post("/api/auth/local-bootstrap").json()["user"]["id"] == 1
        hdr = {"Authorization": f"Bearer {first.json()['token']}"}
        assert client.get("/api/auth/me", headers=hdr).json()["username"] == "local"


def test_bundle_access_control(tmp_path: Path, upstream):
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"mode": "cookie", "value": "session=1"}, channel="web")
    with TestClient(create_app(cfg)) as client:
        url = "/api/accounts/1/desktop-auth-bundle"
        assert client.post(url).status_code == 401
        assert client.post(url, headers=_hdr(cfg, 2)).status_code == 404
        assert client.post(url, headers=_hdr(cfg, 1)).status_code == 400
    assert upstream["seen_rts"] == []


def test_bundle_rotates_rt_and_fills_account_meta(tmp_path: Path, upstream):
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"rt": RT_OLD})
    with TestClient(create_app(cfg)) as client:
        resp = client.post("/api/accounts/1/desktop-auth-bundle", headers=_hdr(cfg))
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    body = resp.json()
    assert body["auth"]["accessToken"] == AT
    assert body["auth"]["refreshToken"] == RT_NEW
    assert body["auth"]["expiresAt"] - body["auth"]["lastRefreshTime"] == 3600 * 1000
    assert body["account"]["nickname"] == "官方昵称"

    stored = _stored_cred(cfg)
    assert stored["rt"] == RT_NEW
    assert stored["local_account_meta"]["account"]["uid"] == UID


def test_bundle_never_pairs_token_with_other_account(tmp_path: Path, upstream):
    """已存资料属于别的 uid 时必须丢弃；官方查询失败则降级为令牌自带的 uid。"""
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"rt": RT_OLD, "local_account_meta": {"account": {"uid": "someone-else"}}})
    upstream["accounts_ok"] = False
    with TestClient(create_app(cfg)) as client:
        body = client.post("/api/accounts/1/desktop-auth-bundle", headers=_hdr(cfg)).json()
    assert body["account"]["uid"] == UID
    assert body["account"]["nickname"] == "主号"


def test_bundle_upstream_failures(tmp_path: Path, upstream):
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"rt": RT_OLD})
    with TestClient(create_app(cfg)) as client:
        upstream["refresh_status"] = 502
        assert client.post("/api/accounts/1/desktop-auth-bundle", headers=_hdr(cfg)).status_code == 502
        assert client.get("/api/accounts", headers=_hdr(cfg)).json()["items"][0]["health_status"] == "unknown"
        upstream["refresh_status"] = 401
        assert client.post("/api/accounts/1/desktop-auth-bundle", headers=_hdr(cfg)).status_code == 401
        assert client.get("/api/accounts", headers=_hdr(cfg)).json()["items"][0]["health_status"] == "auth_expired"
    assert _stored_cred(cfg)["rt"] == RT_OLD


def test_import_with_meta_is_encrypted_and_deduplicated(tmp_path: Path, upstream):
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"mode": "cookie", "value": "session=1"}, channel="web")
    meta = {"account": {"uid": UID, "nickname": "昵称", "phoneNumber": "13800000000"}}
    payload = {"alias": "本机号", "auth_channel": "rt", "raw_credential": RT_OLD, "local_account_meta": meta}
    with TestClient(create_app(cfg)) as client:
        first = client.post("/api/accounts", headers=_hdr(cfg), json=payload)
        assert first.status_code == 200, first.text
        assert "13800000000" not in first.text
        again = client.post("/api/accounts", headers=_hdr(cfg), json={**payload, "alias": "别的名字"})
        assert again.json()["id"] == first.json()["id"]
        assert again.json()["alias"] == "本机号"
        # 其他用户导入同一账号互不影响
        other = client.post("/api/accounts", headers=_hdr(cfg, 2), json=payload)
        assert other.json()["id"] != first.json()["id"]
    assert b"13800000000" not in cfg.db_path.read_bytes()


def test_import_deduplicates_account_added_without_meta(tmp_path: Path, upstream):
    """官方登录或粘贴 RT 入库时没有 local_account_meta，再导入同一 uid 不得另开一条。"""
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"rt": RT_OLD})
    meta = {"account": {"uid": UID, "nickname": "本机昵称"}}
    payload = {"alias": "本机号", "auth_channel": "rt", "raw_credential": RT_OLD, "local_account_meta": meta}
    with TestClient(create_app(cfg)) as client:
        imported = client.post("/api/accounts", headers=_hdr(cfg), json=payload)
        assert imported.status_code == 200, imported.text
        assert imported.json()["id"] == 1
        assert imported.json()["alias"] == "主号"
        items = client.get("/api/accounts", headers=_hdr(cfg)).json()["items"]
        assert [item["id"] for item in items] == [1]
    stored = _stored_cred(cfg)
    assert stored["local_account_meta"]["account"]["uid"] == UID


def test_local_import_returns_rotated_tokens_for_client_writeback(tmp_path: Path, upstream):
    """导入会刷新 RT；响应必须带回新令牌，供桌面端写回本机客户端。列表接口仍不得返回令牌。"""
    cfg = _make_settings(tmp_path)
    _seed(cfg, {"mode": "cookie", "value": "session=1"}, channel="web")
    payload = {
        "alias": "本机号",
        "auth_channel": "rt",
        "raw_credential": RT_OLD,
        "local_account_meta": {"account": {"uid": UID, "nickname": "昵称"}},
    }
    with TestClient(create_app(cfg)) as client:
        created = client.post("/api/accounts", headers=_hdr(cfg), json=payload)
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["client_sync"]["refreshToken"] == RT_NEW
        assert body["client_sync"]["accessToken"] == AT
        listed = client.get("/api/accounts", headers=_hdr(cfg)).json()["items"]
        assert all("client_sync" not in item for item in listed)
        pasted = client.post(
            "/api/accounts",
            headers=_hdr(cfg),
            json={"alias": "粘贴号", "auth_channel": "rt", "raw_credential": RT_OLD},
        )
        assert pasted.status_code == 200, pasted.text
        assert "client_sync" not in pasted.json()
        created_id = body["id"]
    with sqlite3.connect(cfg.db_path) as conn:
        enc = conn.execute("SELECT credential_enc FROM wb_accounts WHERE id = ?", (created_id,)).fetchone()[0]
    assert decrypt_json(enc, cfg.secret_key)["rt"] == RT_NEW


def test_credential_update_waits_for_account_lock(tmp_path: Path, upstream):
    """切号占用账号锁期间，更新凭证必须等待，不能把刚轮换的 RT 盖掉。"""
    import asyncio

    from app.services.runner import account_lock

    cfg = _make_settings(tmp_path)
    _seed(cfg, {"rt": RT_OLD})

    async def scenario():
        lock = account_lock(1)
        await lock.acquire()
        task = asyncio.create_task(
            accounts_router.update_account(
                1,
                accounts_router.UpdateAccountReq(raw_credential=RT_OLD),
                {"id": 1},
                cfg,
            )
        )
        await asyncio.sleep(0.2)
        assert not task.done()
        lock.release()
        result = await task
        assert result["id"] == 1

    asyncio.run(scenario())
    assert _stored_cred(cfg)["rt"] == RT_NEW


def test_scheduled_run_keeps_account_meta(tmp_path: Path, upstream):
    """签到任务轮换 RT 时不能丢掉导入时保存的账号资料。"""
    import asyncio

    cfg = _make_settings(tmp_path)
    meta = {"account": {"uid": UID}}
    _seed(cfg, {"rt": RT_OLD, "local_account_meta": meta})
    asyncio.run(run_account(cfg, 1, action="refresh"))
    assert _stored_cred(cfg) == {"rt": RT_NEW, "local_account_meta": meta}


def test_cors_only_allows_configured_origins(tmp_path: Path):
    app = create_app(replace(_make_settings(tmp_path), cors_origins=("tauri://localhost",)))
    with TestClient(app) as client:
        ok = client.get("/api/health", headers={"Origin": "tauri://localhost"})
        assert ok.headers["access-control-allow-origin"] == "tauri://localhost"
        bad = client.get("/api/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in bad.headers
