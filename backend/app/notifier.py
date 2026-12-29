from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
from typing import Any

import httpx

from .crypto import mask_secret

TARGET_CHANNELS = ("feishu", "dingtalk", "wecom", "telegram", "bark", "webhook")

CHANNEL_SPECS: dict[str, dict[str, Any]] = {
    "feishu": {"label": "飞书机器人", "required": ["webhook"], "secret_fields": ["webhook", "secret"]},
    "dingtalk": {"label": "钉钉机器人", "required": ["webhook"], "secret_fields": ["webhook", "secret"]},
    "wecom": {"label": "企业微信机器人", "required": ["webhook"], "secret_fields": ["webhook", "secret"]},
    "telegram": {"label": "Telegram Bot", "required": ["bot_token", "chat_id"], "secret_fields": ["bot_token"]},
    "bark": {"label": "Bark (iOS)", "required": ["device_key"], "secret_fields": ["device_key"]},
    "webhook": {"label": "通用 Webhook", "required": ["url"], "secret_fields": ["url"]},
}


def _sign_dingtalk_feishu(webhook: str, secret: str | None, kind: str) -> str:
    if not secret:
        return webhook
    timestamp = str(round(time.time() * 1000)) if kind == "dingtalk" else str(int(time.time()))
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"), string_to_sign.encode("utf-8"), digestmod=hashlib.sha256
    ).digest()
    if kind == "dingtalk":
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    else:
        sign = base64.b64encode(hmac_code).decode("utf-8")
    sep = "&" if "?" in webhook else "?"
    return f"{webhook}{sep}sign={sign}&timestamp={timestamp}"


def _sign_wecom(webhook: str, secret: str | None) -> str:
    if not secret:
        return webhook
    timestamp = str(int(time.time()))
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"), string_to_sign.encode("utf-8"), digestmod=hashlib.sha256
    ).digest()
    sign = base64.b64encode(hmac_code).decode("utf-8")
    sep = "&" if "?" in webhook else "?"
    return f"{webhook}{sep}sign={sign}&timestamp={timestamp}"


def _build_request(channel: str, cfg: dict[str, Any], title: str, content: str) -> tuple[str, dict[str, Any]]:
    if channel == "dingtalk":
        url = _sign_dingtalk_feishu(cfg["webhook"], cfg.get("secret"), "dingtalk")
        return url, {"msgtype": "markdown", "markdown": {"title": title, "text": content}}
    if channel == "feishu":
        url = _sign_dingtalk_feishu(cfg["webhook"], cfg.get("secret"), "feishu")
        return url, {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": title}},
                "elements": [{"tag": "markdown", "content": content}],
            },
        }
    if channel == "wecom":
        url = _sign_wecom(cfg["webhook"], cfg.get("secret"))
        md_text = f"### {title}\n{content}" if title else content
        return url, {"msgtype": "markdown", "markdown": {"content": md_text}}
    if channel == "telegram":
        url = f"https://api.telegram.org/bot{cfg['bot_token']}/sendMessage"
        return url, {"chat_id": cfg["chat_id"], "text": f"{title}\n\n{content}"}
    if channel == "bark":
        server = (cfg.get("server") or "https://api.day.app").rstrip("/")
        return f"{server}/push", {"title": title, "body": content, "device_key": cfg["device_key"]}
    if channel == "webhook":
        tpl = cfg.get("payload_template")
        if tpl:
            escaped_title = json.dumps(title, ensure_ascii=False)[1:-1]
            escaped_content = json.dumps(content, ensure_ascii=False)[1:-1]
            text = str(tpl).replace("{title}", escaped_title).replace("{content}", escaped_content)
            return cfg["url"], json.loads(text)
        return cfg["url"], {"title": title, "content": content}
    raise ValueError(f"不支持的推送渠道: {channel}")


def mask_push_channels(channels: dict[str, Any]) -> dict[str, Any]:
    masked: dict[str, Any] = {}
    for ch in TARGET_CHANNELS:
        raw = channels.get(ch)
        if not isinstance(raw, dict):
            continue
        spec = CHANNEL_SPECS[ch]
        item = dict(raw)
        for sf in spec["secret_fields"]:
            if item.get(sf):
                item[sf] = mask_secret(str(item[sf]))
        masked[ch] = item
    return masked


def merge_push_channels(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for ch in TARGET_CHANNELS:
        inc = incoming.get(ch)
        if not isinstance(inc, dict):
            continue
        if not inc.get("enabled"):
            # 允许关闭但保留结构（若传入了新配置）或直接保存 enabled=False
            prev = existing.get(ch) if isinstance(existing.get(ch), dict) else {}
            item = dict(inc)
            for sf in CHANNEL_SPECS[ch]["secret_fields"]:
                val = str(item.get(sf) or "")
                if val.startswith("******") and prev.get(sf):
                    item[sf] = prev[sf]
            merged[ch] = item
            continue

        prev = existing.get(ch) if isinstance(existing.get(ch), dict) else {}
        item = dict(inc)
        for sf in CHANNEL_SPECS[ch]["secret_fields"]:
            val = str(item.get(sf) or "").strip()
            if val.startswith("******"):
                item[sf] = prev.get(sf, "")
            else:
                item[sf] = val
        for req_key in CHANNEL_SPECS[ch]["required"]:
            if not str(item.get(req_key) or "").strip():
                raise ValueError(f"{CHANNEL_SPECS[ch]['label']} 缺少必填项: {req_key}")
        merged[ch] = item
    return merged


def push_send(
    title: str,
    content: str,
    channels_cfg: dict[str, Any],
    target_channels: list[str] | None = None,
    timeout: float = 10.0,
    client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    targets = target_channels or [
        ch for ch in TARGET_CHANNELS if isinstance(channels_cfg.get(ch), dict) and channels_cfg[ch].get("enabled")
    ]
    results: list[dict[str, Any]] = []
    own = client is None
    cli = client or httpx.Client(timeout=timeout)
    try:
        for ch in targets:
            spec = CHANNEL_SPECS.get(ch)
            if spec is None:
                results.append({"channel": ch, "status": "unconfigured", "http_code": None, "detail": "未知渠道"})
                continue
            cfg = channels_cfg.get(ch)
            if not isinstance(cfg, dict):
                results.append({"channel": ch, "status": "unconfigured", "http_code": None, "detail": "未配置"})
                continue
            missing = [k for k in spec["required"] if not str(cfg.get(k) or "").strip()]
            if missing:
                results.append(
                    {
                        "channel": ch,
                        "status": "unconfigured",
                        "http_code": None,
                        "detail": "缺少配置: " + ",".join(missing),
                    }
                )
                continue
            try:
                url, payload = _build_request(ch, cfg, title, content)
                resp = cli.post(url, json=payload, headers={"Content-Type": "application/json"})
                ok = 200 <= resp.status_code < 300
                if ok:
                    try:
                        rdata = resp.json()
                        if isinstance(rdata, dict):
                            if "errcode" in rdata and rdata["errcode"] != 0:
                                ok = False
                            elif ch == "feishu" and rdata.get("code", 0) != 0:
                                ok = False
                            elif ch == "telegram" and rdata.get("ok") is False:
                                ok = False
                            elif ch == "bark" and rdata.get("code", 200) != 200:
                                ok = False
                    except Exception:
                        pass
                detail = resp.text[:200].replace("\n", " ")
                results.append(
                    {
                        "channel": ch,
                        "status": "ok" if ok else "failed",
                        "http_code": resp.status_code,
                        "detail": detail or f"HTTP {resp.status_code}",
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "channel": ch,
                        "status": "failed",
                        "http_code": None,
                        "detail": str(exc)[:200],
                    }
                )
    finally:
        if own:
            cli.close()
    return results
