from __future__ import annotations

import base64
import json
import random
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

PLUGIN_API = "https://copilot.tencent.com"
REFRESH_PATH = "/v2/plugin/auth/token/refresh"
OAUTH_STATE_PATH = "/v2/plugin/auth/state"
OAUTH_TOKEN_PATH = "/v2/plugin/auth/token"
ACCOUNTS_PATH = "/v2/plugin/accounts"
DEFAULT_AUTH_DOMAIN = "www.codebuddy.cn"

RT_BILLING_DOMAIN = "https://www.codebuddy.cn"
WEB_CHECKIN_DOMAINS = ["https://www.workbuddy.cn", "https://www.codebuddy.cn"]
TRAVEL_DOMAIN = "https://www.workbuddy.cn"

STATUS_PATH = "/v2/billing/meter/checkin-activity-status"
CHECKIN_PATH = "/v2/billing/meter/daily-checkin"
RESOURCE_SUMMARY_PATH = "/billing/meter/get-user-resource-summary"
FREE_PACKAGES_PATH = "/billing/meter/get-user-resource-free-packages"
PAID_PACKAGES_PATH = "/billing/meter/get-user-resource-paid-packages"
TRAVEL_STATUS_PATH = "/activity/growth/buddy/travel/status"
TRAVEL_CONFIG_PATH = "/activity/growth/buddy/travel/config"
TRAVEL_CLAIM_PATH = "/activity/growth/buddy/travel/claim"
TRAVEL_DEPART_PATH = "/activity/growth/buddy/travel/depart"
GROWTH_ENERGY_PATH = "/activity/growth/energy"

AUTH_CODE_PREFIX = "WBAUTH1:"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) "
    "Gecko/20100101 Firefox/156.0"
)

TRAVEL_STATE_TEXT = {
    "idle": "空闲（可派遣）",
    "traveling": "旅行中",
    "arrived": "已到达（待领取）",
}

STREAK_TIERS = [
    {"streak_days": 7, "credit": 50, "energy": 3, "makeup_card": 1, "lottery": 1, "type": "累计发放"},
    {"streak_days": 14, "credit": 100, "energy": 4, "makeup_card": 1, "lottery": 1, "type": "累计发放"},
    {"streak_days": 28, "credit": 150, "energy": 5, "makeup_card": 1, "lottery": 1, "type": "主动兑换"},
]

FREE_PACKAGE_CODES = [
    "TCACA_code_001_PqouKr6QWV",
    "TCACA_code_008_cfWoLwvjU4",
    "TCACA_code_035_ArVxJcGDsm",
    "TCACA_code_006_DbXS0lrypC",
    "TCACA_code_039_KRcQj7wUat",
    "TCACA_code_040_mi9rCYg46x",
    "TCACA_code_007_nzdH5h4Nl0",
    "TCACA_code_028_NtpWi0jzXs",
    "TCACA_code_037_WxOD3MpI2o",
    "TCACA_code_029_6wCGEWquYy",
    "TCACA_code_030_BjSt89qTvr",
]

PAID_PACKAGE_CODES = [
    "TCACA_code_002_AkiJS3ZHF5",
    "TCACA_code_005_maRGyrHhw1",
    "TCACA_code_003_FAnt7lcmRT",
    "TCACA_code_023_4xbGhMrE6q",
    "TCACA_code_026_BaESVICNoi",
    "TCACA_code_027_0FCGVA6vSa",
    "TCACA_code_043_6oIkxT7Z0S",
    "TCACA_code_009_0XmEQc2xOf",
    "TCACA_code_038_OhvqZtiPKr",
    "TCACA_code_036_lupO5WgNdG",
]

HTTP_TIMEOUT = 15.0


class AuthExpiredError(RuntimeError):
    pass


class ProtocolError(RuntimeError):
    pass


def mask_credential_summary(channel: str, cred: dict[str, Any]) -> str:
    if channel == "rt":
        rt = str(cred.get("rt") or "")
        if len(rt) > 12:
            return f"rt({rt[:6]}...{rt[-4:]})"
        return "rt(******)"
    mode = cred.get("mode", "cookie")
    val = str(cred.get("value") or "")
    if mode == "cookie":
        return f"cookie({len(val)} chars)"
    if len(val) > 12:
        return f"bearer({val[:6]}...{val[-4:]})"
    return "bearer(******)"


def _b64url_decode(text: str) -> bytes:
    s = re.sub(r"\s+", "", text or "").rstrip("=")
    s = s.replace("+", "-").replace("/", "_")
    pad = (-len(s)) % 4
    return base64.urlsafe_b64decode(s + "=" * pad)


def _origin_of(url: str) -> str:
    m = re.match(r"^(https?://[^/]+)", (url or "").strip())
    return m.group(1) if m else ""


def parse_rt_input(raw_text: str) -> dict[str, Any]:
    s = (raw_text or "").strip()
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and obj.get("rt"):
                s = str(obj["rt"]).strip()
        except Exception:
            pass
    if len(s) < 60 or s.count(".") != 2 or not all(ch.isalnum() or ch in "-_.~" for ch in s):
        raise ValueError("Refresh Token 格式无效，应为完整的 JWT 三段式长效令牌")
    return {"rt": s}


def parse_auth_code(text: str) -> dict[str, Any] | None:
    s = (text or "").strip()
    idx = s.find(AUTH_CODE_PREFIX)
    if idx < 0:
        return None
    raw = s[idx + len(AUTH_CODE_PREFIX) :].strip()
    raw = raw.split()[0] if raw and not raw.startswith("{") else raw
    try:
        obj = json.loads(_b64url_decode(raw).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(obj, dict) or not obj.get("value"):
        return None
    return obj


def _parts_from_code(obj: dict[str, Any]) -> dict[str, Any] | None:
    mode = (obj.get("mode") or "").strip().lower()
    val = (obj.get("value") or "").strip()
    if not val:
        return None
    parts: dict[str, Any] = {
        "ua": obj.get("ua") or None,
        "cookie": None,
        "authorization": None,
        "url": obj.get("domain") or None,
    }
    if mode == "cookie":
        parts["cookie"] = val
    elif val.lower().startswith("bearer "):
        parts["authorization"] = val
    else:
        parts["authorization"] = "Bearer " + val
    return parts


def _split_shell_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n:
                i += 1
                cur.append(text[i])
            else:
                cur.append(ch)
        else:
            if ch in ("'", '"'):
                quote = ch
            elif ch == "\\":
                if i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in ("\n", "\r"):
                        i += 1
                        if nxt == "\r" and i + 1 < n and text[i + 1] == "\n":
                            i += 1
                    else:
                        i += 1
                        cur.append(text[i])
            elif ch.isspace():
                if cur:
                    tokens.append("".join(cur))
                    cur = []
            else:
                cur.append(ch)
        i += 1
    if cur:
        tokens.append("".join(cur))
    return tokens


def _absorb_header(parts: dict[str, Any], header: str) -> None:
    name, _, val = (header or "").partition(":")
    nm = name.strip().lower()
    val = val.strip()
    if not nm:
        return
    if nm == "user-agent":
        parts["ua"] = val
    elif nm == "cookie":
        parts["cookie"] = val
    elif nm == "authorization":
        parts["authorization"] = val


def parse_curl(text: str) -> dict[str, Any] | None:
    tokens = _split_shell_tokens(text or "")
    if not tokens:
        return None
    parts: dict[str, Any] = {"ua": None, "cookie": None, "authorization": None, "url": None}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()
        if low in ("-h", "--header"):
            i += 1
            if i < len(tokens):
                _absorb_header(parts, tokens[i])
        elif low.startswith("--header="):
            _absorb_header(parts, tok.split("=", 1)[1])
        elif low in ("-b", "--cookie"):
            i += 1
            if i < len(tokens):
                parts["cookie"] = tokens[i].strip()
        elif low.startswith("--cookie="):
            parts["cookie"] = tok.split("=", 1)[1].strip()
        elif low == "--url":
            i += 1
            if i < len(tokens):
                parts["url"] = tokens[i].strip()
        elif low.startswith("--url="):
            parts["url"] = tok.split("=", 1)[1].strip()
        elif low.startswith("http") and not parts["url"]:
            parts["url"] = tok
        i += 1
    if not (parts["cookie"] or parts["authorization"]):
        return None
    return parts


def parse_raw_credential(text: str) -> dict[str, Any] | None:
    s = (text or "").strip()
    if not s:
        return None
    low = s.lower()
    if low.startswith("bearer "):
        return {"ua": None, "cookie": None, "authorization": s, "url": None}
    if low.startswith("eyj") or ("." in s and "=" not in s and ";" not in s):
        return {"ua": None, "cookie": None, "authorization": "Bearer " + s, "url": None}
    if "=" in s:
        return {"ua": None, "cookie": s, "authorization": None, "url": None}
    return None


def parse_web_candidates(raw_text: str) -> list[dict[str, Any]]:
    parts = None
    code_obj = parse_auth_code(raw_text)
    if code_obj:
        parts = _parts_from_code(code_obj)
    if parts is None:
        parts = parse_curl(raw_text) or parse_raw_credential(raw_text)
    if parts is None:
        raise ValueError("无法识别网页凭据，请粘贴 WBAUTH1 授权码、Copy as cURL 或 Cookie/Bearer 字符串")

    ua = parts.get("ua") or DEFAULT_UA
    dom = _origin_of(parts.get("url") or "")
    candidates: list[dict[str, Any]] = []
    if parts.get("cookie"):
        candidates.append(
            {
                "mode": "cookie",
                "value": str(parts["cookie"]).strip(),
                "user_agent": ua,
                "domain": dom,
            }
        )
    auth = (parts.get("authorization") or "").strip()
    if auth:
        val = re.sub(r"^bearer\s+", "", auth, flags=re.I).strip()
        if val:
            candidates.append(
                {
                    "mode": "bearer",
                    "value": val,
                    "user_agent": ua,
                    "domain": dom,
                }
            )
    if not candidates:
        raise ValueError("未提取到有效的 Cookie 或 Bearer 凭据")
    return candidates


def _build_headers(cred: dict[str, Any], base: str, is_rt_bearer: bool = False) -> dict[str, str]:
    b = (base or "").rstrip("/")
    if is_rt_bearer:
        return {
            "Authorization": f"Bearer {cred['access_token']}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "User-Agent": DEFAULT_UA,
        }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
        "X-Client-Platform": "web",
        "Origin": b,
        "Referer": b + "/",
        "User-Agent": cred.get("user_agent") or DEFAULT_UA,
    }
    mode = cred.get("mode")
    val = str(cred.get("value") or "")
    if mode == "cookie":
        headers["Cookie"] = val
    elif mode == "bearer":
        headers["Authorization"] = f"Bearer {val}"
    return headers


def _create_client() -> httpx.Client:
    return httpx.Client(timeout=HTTP_TIMEOUT)


def _request_json(
    client: httpx.Client,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    try:
        resp = client.request(method, url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        return 0, {"_error": str(exc)[:200]}
    try:
        data = resp.json()
        if not isinstance(data, dict):
            data = {"data": data}
    except Exception:
        data = {"_raw": resp.text[:300]}
    return resp.status_code, data


def start_plugin_oauth(client: httpx.Client | None = None) -> dict[str, str]:
    """发起官方 WorkBuddy 插件 OAuth 登录，返回 state 与官方登录页 URL。"""
    own = client is None
    cli = client or _create_client()
    try:
        headers = {
            "X-Product": "SaaS",
            "User-Agent": "CLI/2.108.1 CodeBuddy/2.108.1",
            "Content-Type": "application/json",
        }
        st, body = _request_json(
            cli, "POST", f"{PLUGIN_API}{OAUTH_STATE_PATH}?platform=workbuddy", headers, {}
        )
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        state = data.get("state") if isinstance(data, dict) else None
        auth_url = data.get("authUrl") or data.get("url") if isinstance(data, dict) else None
        if st != 200 or not state or not auth_url:
            raise ProtocolError(f"创建官方授权会话失败：{body.get('msg') or f'HTTP {st}'}")
        return {"state": str(state), "auth_url": str(auth_url)}
    finally:
        if own:
            cli.close()


def poll_plugin_oauth(state: str, client: httpx.Client | None = None) -> dict[str, Any]:
    """轮询官方插件 OAuth 登录状态，完成时返回 refreshToken / accessToken。"""
    own = client is None
    cli = client or _create_client()
    try:
        headers = {
            "X-Product": "SaaS",
            "User-Agent": "CLI/2.108.1 CodeBuddy/2.108.1",
        }
        st, body = _request_json(
            cli, "GET", f"{PLUGIN_API}{OAUTH_TOKEN_PATH}?state={state}", headers, None
        )
        code = body.get("code")
        if code == 11217 or (st == 200 and code is not None and code != 0 and "login" in str(body.get("msg", "")).lower()):
            return {"status": "pending"}
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        if st == 200 and code == 0 and (data.get("refreshToken") or data.get("accessToken") or data.get("token")):
            return {
                "status": "completed",
                "refresh_token": data.get("refreshToken") or "",
                "access_token": data.get("accessToken") or data.get("token") or "",
            }
        if st in (404, 202):
            return {"status": "pending"}
        return {"status": "failed", "message": str(body.get("msg") or f"HTTP {st}")}
    finally:
        if own:
            cli.close()


def exchange_refresh_token(rt: str, client: httpx.Client | None = None) -> tuple[str, str | None]:
    """用长效令牌换取 accessToken；第二个返回值仅在上游轮换了 RT 时非空。"""
    data = exchange_refresh_token_full(rt, client)
    return data["accessToken"], (data["refreshToken"] if data["rotated"] else None)


def exchange_refresh_token_full(rt: str, client: httpx.Client | None = None) -> dict[str, Any]:
    """刷新长效令牌并返回完整认证字段；refreshToken 始终是当前有效的那一个。"""
    own = client is None
    cli = client or _create_client()
    try:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": DEFAULT_UA,
            "X-Refresh-Token": rt,
            "X-Auth-Refresh-Source": "plugin",
            "X-Domain": "copilot.tencent.com",
        }
        st, body = _request_json(cli, "POST", PLUGIN_API + REFRESH_PATH, headers, {})
        if st in (401, 403):
            raise AuthExpiredError(f"长效令牌已失效（HTTP {st}）")
        if st == 0 or st >= 500:
            raise ProtocolError(f"刷新长效令牌服务端或网络异常：HTTP {st} {body.get('_error') or body.get('msg') or ''}".strip())
        code = body.get("code")
        data = body.get("data")
        if code != 0 or not isinstance(data, dict) or not data.get("accessToken"):
            msg = str(body.get("msg") or f"code={code}")
            if code in (401, 403, 10002, 10003) or any(k in msg.lower() for k in ("过期", "失效", "invalid", "expired", "unauth")):
                raise AuthExpiredError(f"长效令牌刷新失败：{msg}")
            raise ProtocolError(f"长效令牌临时刷新异常：{msg}")
        new_rt = str(data.get("refreshToken") or "") or rt
        return {
            "accessToken": str(data["accessToken"]),
            "refreshToken": new_rt,
            "expiresIn": data.get("expiresIn"),
            "refreshExpiresIn": data.get("refreshExpiresIn"),
            "domain": data.get("domain") or DEFAULT_AUTH_DOMAIN,
            "tokenType": data.get("tokenType") or "Bearer",
            "sessionState": data.get("sessionState"),
            "rotated": new_rt != rt,
        }
    finally:
        if own:
            cli.close()


def token_subject(access_token: str) -> str | None:
    """读取 accessToken 的 sub（即账号 uid）。仅用于比对账号归属，不做签名校验。"""
    try:
        sub = json.loads(_b64url_decode(access_token.split(".")[1])).get("sub")
    except Exception:
        return None
    return str(sub) if sub else None


def fetch_local_account_meta(
    access_token: str, domain: str, client: httpx.Client | None = None
) -> dict[str, Any] | None:
    """查询官方账号资料并整理成客户端 .info 所需结构；查询失败返回 None，由调用方降级。"""
    own = client is None
    cli = client or _create_client()
    try:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "X-Domain": domain,
            "User-Agent": DEFAULT_UA,
        }
        st, body = _request_json(cli, "GET", PLUGIN_API + ACCOUNTS_PATH, headers)
    finally:
        if own:
            cli.close()
    data = body.get("data")
    items = data.get("accounts") if isinstance(data, dict) else None
    if st != 200 or body.get("code") != 0 or not isinstance(items, list):
        return None
    all_accounts = [a for a in items if isinstance(a, dict) and a.get("uid")]
    uid = token_subject(access_token)
    mine = [a for a in all_accounts if uid is None or a["uid"] == uid]
    if not mine:
        return None
    current = next((a for a in mine if a.get("lastLogin")), mine[0])
    return {
        "account": current,
        "accounts": [a for a in all_accounts if a.get("pluginEnabled")],
        "all_accounts": all_accounts,
    }


def _probe_web_status(
    client: httpx.Client, cred: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    domains: list[str] = []
    for d in [cred.get("domain")] + WEB_CHECKIN_DOMAINS:
        clean = (d or "").rstrip("/")
        if clean and clean not in domains:
            domains.append(clean)

    last_st = 0
    last_body: dict[str, Any] = {}
    for base in domains:
        st, body = _request_json(
            client, "POST", base + STATUS_PATH, _build_headers(cred, base), {}
        )
        if st == 200 and body.get("code") == 0 and isinstance(body.get("data"), dict):
            return base, body["data"]
        last_st, last_body = st, body

    if last_st in (401, 403):
        raise AuthExpiredError(f"网页会话已失效或未通过鉴权（HTTP {last_st}）")
    if last_st == 0:
        raise ProtocolError(f"查询状态网络异常：{last_body.get('_error', '未知错误')}")
    msg = last_body.get("msg") or f"HTTP {last_st}"
    if "未登录" in str(msg) or "过期" in str(msg) or "失效" in str(msg):
        raise AuthExpiredError(f"网页会话已失效：{msg}")
    raise ProtocolError(f"查询加油站状态失败：{msg}")


def _fetch_rt_status(client: httpx.Client, access_token: str) -> dict[str, Any]:
    headers = _build_headers({"access_token": access_token}, RT_BILLING_DOMAIN, is_rt_bearer=True)
    st, body = _request_json(client, "POST", RT_BILLING_DOMAIN + STATUS_PATH, headers, {})
    if st in (401, 403):
        raise AuthExpiredError(f"接口令牌已失效（HTTP {st}）")
    if st == 0:
        raise ProtocolError(f"查询状态网络异常：{body.get('_error', '未知错误')}")
    if st != 200 or body.get("code") != 0 or not isinstance(body.get("data"), dict):
        raise ProtocolError(f"查询加油站状态失败：{body.get('msg') or f'HTTP {st}'}")
    return body["data"]


def _travel_get(
    client: httpx.Client,
    channel: str,
    runtime_cred: dict[str, Any],
    path: str,
) -> dict[str, Any] | None:
    headers = _build_headers(runtime_cred, TRAVEL_DOMAIN, is_rt_bearer=(channel == "rt"))
    st, body = _request_json(client, "GET", TRAVEL_DOMAIN + path, headers, None)
    if st != 200 or body.get("code") != 0:
        return None
    data = body.get("data")
    return data if isinstance(data, dict) else None


def _travel_post(
    client: httpx.Client,
    channel: str,
    runtime_cred: dict[str, Any],
    path: str,
    payload: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    headers = _build_headers(runtime_cred, TRAVEL_DOMAIN, is_rt_bearer=(channel == "rt"))
    return _request_json(client, "POST", TRAVEL_DOMAIN + path, headers, payload)


def _fmt_duration(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours > 0:
        return f"{hours} 小时 {minutes} 分"
    if minutes > 0:
        return f"{minutes} 分钟"
    return f"{seconds} 秒"


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value[:19], fmt)
        except Exception:
            continue
    return None


def _parse_expire_ts(value: Any, tz_info: ZoneInfo) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = int(value)
        return ts // 1000 if ts > 10**11 else ts
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            ts = int(s)
            return ts // 1000 if ts > 10**11 else ts
        dt = _parse_dt(s)
        if dt is not None:
            return int(dt.replace(tzinfo=tz_info).timestamp())
    return None


def _to_number(val: Any) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def _fetch_resource_metrics(
    client: httpx.Client,
    channel: str,
    runtime_cred: dict[str, Any],
    checkin_base: str,
    tz: str = "Asia/Shanghai",
    now_ts: int | None = None,
) -> dict[str, Any]:
    """查询真实可用积分余额与 48 小时内即将过期的积分（静默降级，不影响主流程）。"""
    import time as _time

    tz_info = ZoneInfo(tz)
    current_ts = now_ts if now_ts is not None else int(_time.time())
    cutoff_ts = current_ts + 48 * 3600
    today = datetime.fromtimestamp(current_ts, tz=tz_info).strftime("%Y-%m-%d")
    headers = _build_headers(runtime_cred, checkin_base, is_rt_bearer=(channel == "rt"))

    # 1. 资源汇总：真实可用总积分 TotalCredits
    available_credits: int | float | None = None
    subscription_name: str | None = None
    st_s, body_s = _request_json(client, "POST", checkin_base + RESOURCE_SUMMARY_PATH, headers, {})
    if st_s == 200 and body_s.get("code") == 0 and isinstance(body_s.get("data"), dict):
        sdata = body_s["data"]
        subscription_name = sdata.get("SubscriptionPackageName") or None
        raw_total = sdata.get("TotalCredits")
        if raw_total is not None and raw_total != "":
            val = round(_to_number(raw_total), 2)
            available_credits = int(val) if val.is_integer() else val
        elif isinstance(sdata.get("Packages"), list):
            val = round(sum(_to_number(p.get("CycleRemainCapacity")) for p in sdata["Packages"] if isinstance(p, dict)), 2)
            available_credits = int(val) if val.is_integer() else val

    # 2. 免费/付费资源包明细：精确计算 48h 内过期积分
    accounts: list[dict[str, Any]] = []
    any_pkg_ok = False

    free_payload = {
        "PageNumber": 1,
        "PageSize": 200,
        "PackageCodes": FREE_PACKAGE_CODES,
        "Status": [0],
        "SlicePeriodStartTime": f"{today} 00:00:00",
        "SlicePeriodEndTime": f"{today} 23:59:59",
    }
    st_f, body_f = _request_json(client, "POST", checkin_base + FREE_PACKAGES_PATH, headers, free_payload)
    if st_f == 200 and body_f.get("code") == 0 and isinstance(body_f.get("data"), dict):
        any_pkg_ok = True
        accounts.extend(body_f["data"].get("Accounts") or [])

    paid_payload = {
        "PageNumber": 1,
        "PageSize": 200,
        "PackageCodes": PAID_PACKAGE_CODES,
        "Status": [0],
        "NeedRenewInfo": True,
    }
    st_p, body_p = _request_json(client, "POST", checkin_base + PAID_PACKAGES_PATH, headers, paid_payload)
    if st_p == 200 and body_p.get("code") == 0 and isinstance(body_p.get("data"), dict):
        any_pkg_ok = True
        accounts.extend(body_p["data"].get("Accounts") or [])

    if not any_pkg_ok:
        return {
            "available_credits": available_credits,
            "subscription_name": subscription_name,
            "expiring_available": False,
            "expiring_credits": None,
            "expiring_details": [],
        }

    total_expiring = 0.0
    details: list[dict[str, Any]] = []
    for item in accounts:
        if not isinstance(item, dict):
            continue
        pkg_code = str(item.get("PackageCode") or "")
        cycle_ts = _parse_expire_ts(item.get("CycleEndTime"), tz_info)
        deduct_ts = _parse_expire_ts(item.get("DeductionEndTime"), tz_info)
        candidates = [t for t in (cycle_ts, deduct_ts) if t is not None and t > current_ts]
        if not candidates:
            continue
        exp_ts = min(candidates)
        if exp_ts > cutoff_ts:
            continue

        slices = item.get("SlicePeriodUsageDetails")
        if isinstance(slices, list) and slices and isinstance(slices[0], dict) and slices[0].get("SlicePeriodCapacityRemainPrecise") is not None:
            left = _to_number(slices[0].get("SlicePeriodCapacityRemainPrecise"))
        else:
            left = _to_number(item.get("CycleCapacityRemainPrecise"))

        if left <= 0:
            continue
        total_expiring += left
        details.append(
            {
                "package_code": pkg_code,
                "package_name": item.get("PackageName") or pkg_code,
                "remain": round(left, 2) if not left.is_integer() else int(left),
                "expire_at": datetime.fromtimestamp(exp_ts, tz=tz_info).strftime("%Y-%m-%d %H:%M:%S"),
                "expire_ts": exp_ts,
            }
        )

    details.sort(key=lambda x: x["expire_ts"])
    rounded_total = round(total_expiring, 2)
    return {
        "available_credits": available_credits,
        "subscription_name": subscription_name,
        "expiring_available": True,
        "expiring_credits": int(rounded_total) if rounded_total.is_integer() else rounded_total,
        "expiring_details": details,
    }


def _build_snapshot(
    status_data: dict[str, Any],
    travel_status: dict[str, Any] | None,
    travel_config: dict[str, Any] | None,
    energy_data: dict[str, Any] | None,
    resource_metrics: dict[str, Any] | None = None,
    tz: str = "Asia/Shanghai",
) -> dict[str, Any]:
    today = datetime.now(ZoneInfo(tz)).date()
    checkin_dates = status_data.get("checkin_dates") or []
    this_month = [d for d in checkin_dates if isinstance(d, str) and d.startswith(today.strftime("%Y-%m"))]
    week_progress = status_data.get("week_progress") or []
    week_done = sum(1 for x in week_progress if x is True) if isinstance(week_progress, list) else None
    week_total = len(week_progress) if isinstance(week_progress, list) else None

    start_dt = _parse_dt(status_data.get("start_time"))
    end_dt = _parse_dt(status_data.get("end_time"))
    active = status_data.get("active")
    if start_dt and today < start_dt.date():
        activity_status = "未开始"
    elif end_dt and today > end_dt.date():
        activity_status = "已结束"
    else:
        activity_status = "进行中" if active else "未开始"

    remaining_days = None
    if end_dt and activity_status == "进行中":
        remaining_days = max(0, (end_dt.date() - today).days)

    streak_days = status_data.get("streak_days")
    streak_int = streak_days if isinstance(streak_days, int) else 0
    next_streak_day = status_data.get("next_streak_day")
    streak_gap = (
        next_streak_day - streak_int
        if isinstance(next_streak_day, int) and next_streak_day > streak_int
        else None
    )
    upcoming_tiers = [
        {**tier, "remaining": tier["streak_days"] - streak_int}
        for tier in STREAK_TIERS
        if tier["streak_days"] > streak_int
    ]

    locations = []
    if isinstance(travel_config, dict) and isinstance(travel_config.get("locations"), list):
        for loc in travel_config["locations"]:
            if isinstance(loc, dict):
                locations.append(
                    {
                        "id": loc.get("id"),
                        "code": loc.get("code"),
                        "name": loc.get("name") or "未命名地点",
                        "duration_min": loc.get("duration_hours_min"),
                        "duration_max": loc.get("duration_hours_max"),
                        "reward_min": loc.get("reward_credit_min"),
                        "reward_max": loc.get("reward_credit_max"),
                    }
                )

    t_state = None
    t_arrive_at = None
    t_server_now = None
    t_remaining = None
    t_loc_name = None
    t_reward = None
    t_daily_limit = None
    if isinstance(travel_status, dict):
        t_state = travel_status.get("state")
        t_arrive_at = travel_status.get("arrive_at")
        t_server_now = travel_status.get("server_now")
        if t_state == "traveling" and isinstance(t_arrive_at, int) and isinstance(t_server_now, int):
            t_remaining = max(0, t_arrive_at - t_server_now)
        loc = travel_status.get("location")
        if isinstance(loc, dict):
            t_loc_name = loc.get("name")
        t_reward = travel_status.get("reward_credit")
        t_daily_limit = travel_status.get("daily_limit_reached")

    rm = resource_metrics or {}
    available_credits = rm.get("available_credits")
    checkin_total_credits = status_data.get("total_credits")

    return {
        "snapshot_date": today.strftime("%Y-%m-%d"),
        "total_credits": available_credits if available_credits is not None else checkin_total_credits,
        "available_credits": available_credits,
        "checkin_total_credits": checkin_total_credits,
        "subscription_name": rm.get("subscription_name"),
        "expiring_48h_credits": rm.get("expiring_credits"),
        "expiring_48h_available": bool(rm.get("expiring_available")),
        "expiring_48h_details": rm.get("expiring_details") or [],
        "streak_days": streak_days,
        "today_checked_in": bool(status_data.get("today_checked_in")),
        "checkin_dates_this_month": this_month,
        "checkin_dates_total": len(checkin_dates),
        "week_progress": week_progress,
        "week_done": week_done,
        "week_total": week_total,
        "daily_credit": status_data.get("daily_credit"),
        "today_credit": status_data.get("today_credit"),
        "next_streak_day": next_streak_day,
        "streak_gap": streak_gap,
        "streak_schedule": upcoming_tiers,
        "activity": {
            "active": active,
            "status": activity_status,
            "activity_name": status_data.get("activity_name") or status_data.get("theme_name"),
            "start_time": status_data.get("start_time"),
            "end_time": status_data.get("end_time"),
            "remaining_days": remaining_days,
        },
        "travel": {
            "available": travel_status is not None or bool(locations),
            "state": t_state,
            "state_text": TRAVEL_STATE_TEXT.get(str(t_state), str(t_state or "未知")),
            "location_name": t_loc_name,
            "reward_credit": t_reward,
            "arrive_at": t_arrive_at,
            "server_now": t_server_now,
            "remaining_seconds": t_remaining,
            "remaining_text": _fmt_duration(t_remaining),
            "daily_limit_reached": t_daily_limit,
            "energy": (energy_data or {}).get("balance") if isinstance(energy_data, dict) else None,
            "locations": locations,
        },
    }


def validate_and_probe(
    channel: str, raw_text: str, tz: str = "Asia/Shanghai", client: httpx.Client | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    own = client is None
    cli = client or _create_client()
    try:
        if channel == "rt":
            cred = parse_rt_input(raw_text)
            access_token, rotated_rt = exchange_refresh_token(cred["rt"], cli)
            if rotated_rt:
                cred["rt"] = rotated_rt
            # 仅供调用方写回本机客户端；入库前必须弹出，不能加密进凭证
            cred["_access_token"] = access_token
            runtime_cred = {"access_token": access_token}
            status_data = _fetch_rt_status(cli, access_token)
            resource_metrics = _fetch_resource_metrics(cli, "rt", runtime_cred, RT_BILLING_DOMAIN, tz=tz)
            t_status = _travel_get(cli, "rt", runtime_cred, TRAVEL_STATUS_PATH)
            t_config = _travel_get(cli, "rt", runtime_cred, TRAVEL_CONFIG_PATH)
            energy = _travel_get(cli, "rt", runtime_cred, GROWTH_ENERGY_PATH)
            return cred, _build_snapshot(status_data, t_status, t_config, energy, resource_metrics, tz=tz)

        candidates = parse_web_candidates(raw_text)
        last_exc: Exception | None = None
        for cand in candidates:
            try:
                hit_domain, status_data = _probe_web_status(cli, cand)
                cand["domain"] = hit_domain
                resource_metrics = _fetch_resource_metrics(cli, "web", cand, hit_domain, tz=tz)
                t_status = _travel_get(cli, "web", cand, TRAVEL_STATUS_PATH)
                t_config = _travel_get(cli, "web", cand, TRAVEL_CONFIG_PATH)
                energy = _travel_get(cli, "web", cand, GROWTH_ENERGY_PATH)
                return cand, _build_snapshot(status_data, t_status, t_config, energy, resource_metrics, tz=tz)
            except Exception as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc
    finally:
        if own:
            cli.close()


def execute_account_actions(
    channel: str,
    stored_cred: dict[str, Any],
    action: str,
    travel_auto: bool,
    preferred_location_id: int | None = None,
    tz: str = "Asia/Shanghai",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """执行刷新/签到/旅行闭环，返回归一化结果及可能轮换后的新凭据。"""
    own = client is None
    cli = client or _create_client()
    rotated_cred: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []

    try:
        if channel == "rt":
            rt = str(stored_cred["rt"])
            access_token, rotated_rt = exchange_refresh_token(rt, cli)
            if rotated_rt:
                # 保留 local_account_meta 等附加字段，只替换令牌本身
                rotated_cred = {**stored_cred, "rt": rotated_rt}
            runtime_cred = {"access_token": access_token}
            checkin_base = RT_BILLING_DOMAIN
            status_data = _fetch_rt_status(cli, access_token)
        else:
            runtime_cred = dict(stored_cred)
            checkin_base, status_data = _probe_web_status(cli, runtime_cred)
            if checkin_base != stored_cred.get("domain"):
                rotated_cred = {**stored_cred, "domain": checkin_base}

        # 1. 签到分支
        if action in ("checkin", "all"):
            if status_data.get("today_checked_in"):
                results.append(
                    {
                        "task_type": "checkin",
                        "result_status": "skipped",
                        "points_delta": 0,
                        "message": "今日已签到，跳过重复打卡",
                    }
                )
            else:
                hdrs = _build_headers(runtime_cred, checkin_base, is_rt_bearer=(channel == "rt"))
                st, chk = _request_json(cli, "POST", checkin_base + CHECKIN_PATH, hdrs, {})
                code = chk.get("code")
                msg = str(chk.get("msg") or "")
                if st == 200 and code == 0:
                    # 签到成功后重查一次以获取最新积分余额
                    if channel == "rt":
                        status_data = _fetch_rt_status(cli, runtime_cred["access_token"])
                    else:
                        _, status_data = _probe_web_status(cli, runtime_cred)
                    delta = status_data.get("today_credit") or status_data.get("daily_credit")
                    results.append(
                        {
                            "task_type": "checkin",
                            "result_status": "ok",
                            "points_delta": delta if isinstance(delta, int) else None,
                            "message": msg or "每日签到成功",
                        }
                    )
                elif code == 10001 and "已签到" in msg:
                    results.append(
                        {
                            "task_type": "checkin",
                            "result_status": "skipped",
                            "points_delta": 0,
                            "message": msg,
                        }
                    )
                elif st in (401, 403):
                    raise AuthExpiredError(f"签到鉴权失效（HTTP {st}）")
                else:
                    results.append(
                        {
                            "task_type": "checkin",
                            "result_status": "failed",
                            "points_delta": None,
                            "message": msg or f"签到失败（HTTP {st}）",
                        }
                    )

        # 2. 旅行查询与自动闭环分支
        t_status = _travel_get(cli, channel, runtime_cred, TRAVEL_STATUS_PATH)
        t_config = _travel_get(cli, channel, runtime_cred, TRAVEL_CONFIG_PATH)
        energy = _travel_get(cli, channel, runtime_cred, GROWTH_ENERGY_PATH)

        if action in ("travel", "all") and travel_auto:
            if t_status is None:
                results.append(
                    {
                        "task_type": "travel",
                        "result_status": "failed",
                        "points_delta": None,
                        "message": "查询派猫猫旅行状态失败，跳过写操作",
                    }
                )
            else:
                logs: list[str] = []
                claimed_credit = 0
                had_write = False
                had_fail = False

                if t_status.get("state") == "arrived":
                    st_c, body_c = _travel_post(cli, channel, runtime_cred, TRAVEL_CLAIM_PATH, {})
                    if st_c == 200 and body_c.get("code") == 0:
                        had_write = True
                        cdata = body_c.get("data") or {}
                        rc = cdata.get("reward_credit")
                        if isinstance(rc, int):
                            claimed_credit += rc
                        logs.append(f"已领取旅行奖励 +{rc if rc is not None else '?'} 积分")
                        fresh = _travel_get(cli, channel, runtime_cred, TRAVEL_STATUS_PATH)
                        if fresh is not None:
                            t_status = fresh
                    else:
                        had_fail = True
                        logs.append(f"领取失败：{body_c.get('msg') or f'HTTP {st_c}'}")

                if t_status.get("daily_limit_reached"):
                    logs.append("今日派遣已达上限，跳过派出")
                elif t_status.get("state") in (None, "", "idle"):
                    locs = (t_config or {}).get("locations") or []
                    chosen = preferred_location_id
                    if chosen is None:
                        ids = [loc.get("id") for loc in locs if isinstance(loc, dict) and loc.get("id") is not None]
                        chosen = random.choice(ids) if ids else 1
                    st_d, body_d = _travel_post(
                        cli, channel, runtime_cred, TRAVEL_DEPART_PATH, {"location_id": chosen}
                    )
                    if st_d == 200 and body_d.get("code") == 0:
                        had_write = True
                        ddata = body_d.get("data") or {}
                        loc_name = (ddata.get("location") or {}).get("name") or f"地点 {chosen}"
                        logs.append(f"已派出前往【{loc_name}】")
                        fresh = _travel_get(cli, channel, runtime_cred, TRAVEL_STATUS_PATH)
                        if fresh is not None:
                            t_status = fresh
                    else:
                        had_fail = True
                        logs.append(f"派出失败：{body_d.get('msg') or f'HTTP {st_d}'}")
                elif t_status.get("state") == "traveling":
                    logs.append("Buddy 正在旅行中，等待到达")

                results.append(
                    {
                        "task_type": "travel",
                        "result_status": "failed" if had_fail else ("ok" if had_write else "skipped"),
                        "points_delta": claimed_credit if claimed_credit > 0 else None,
                        "message": "；".join(logs) if logs else "旅行状态无变更",
                    }
                )

        if action == "refresh" or not results:
            results.append(
                {
                    "task_type": "refresh",
                    "result_status": "ok",
                    "points_delta": None,
                    "message": "状态快照已刷新",
                }
            )

        resource_metrics = _fetch_resource_metrics(cli, channel, runtime_cred, checkin_base, tz=tz)
        snapshot = _build_snapshot(status_data, t_status, t_config, energy, resource_metrics, tz=tz)
        return {
            "snapshot": snapshot,
            "rotated_cred": rotated_cred,
            "results": results,
        }
    finally:
        if own:
            cli.close()
