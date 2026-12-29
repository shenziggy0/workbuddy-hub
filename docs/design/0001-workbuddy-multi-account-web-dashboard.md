# 设计文档：WorkBuddy 多账号 Web 自动签到与运维看板系统

- 日期：2026-12-29
- 状态：草稿

## 1. 需求理解

当前本机已有的 WorkBuddy 签到与积分脚本均为单机 CLI 形态，凭据固定保存在单文件（`~/.workbuddy/checkin-rt.json` 或 `~/.workbuddy/checkin-cred.json`），不支持小团队多用户隔离、不支持单用户集中托管多个 WorkBuddy 账号，也缺乏可视化看板与按派猫猫旅行到达时间动态触发的常驻调度。
本次需求在 `/Users/ziggy/Documents/projects/Myworkspace/workbuddy-auto` 从零构建一套私有部署的轻量多用户 Web 系统（FastAPI + SQLite + React/Vite + Tailwind CSS），支持首注册超管与邀请制开户、双通道（Refresh Token 自续期与 `WBAUTH1:` / cURL 网页会话）多账号加密托管、智能分频自动签到与派猫猫旅行「先领后派」闭环、现代运维控制台看板以及用户级 6 渠道消息推送，并以本地一键脚本和单容器单端口 Docker 形态交付。

**关键假设与待确认事项**：
- 假设 1：部署环境为单实例运行（单容器或单机单进程），SQLite 开启 `WAL` 模式配合进程内 `asyncio.Lock` 即可满足小团队并发与定时调度需求，无需外部分布式锁。
- 假设 2：服务器容器与 WorkBuddy 官方域名（`https://copilot.tencent.com`、`https://www.codebuddy.cn`、`https://www.workbuddy.cn`）及各推送渠道 Webhook 之间具备直接出网 HTTPS 连通性。
- 假设 3：系统默认按 `Asia/Shanghai`（UTC+8，与上游签到自然日对齐）计算每日签到批次与打卡日历，可通过环境变量 `TZ` 覆盖。
- 待确认事项：当前目标仓库 `/Users/ziggy/Documents/projects/Myworkspace/workbuddy-auto` 为空目录且尚未执行 `git init`，实施代码前是否初始化本地 Git 仓库待确认（不影响本设计文档结构）。

**后续开发必须遵守的设计与开发原则**：
1. **优先复用**：动手前先检索现有代码。上游协议解析、请求头构造、域名探测、旅行状态机、连续奖励分档计算及推送渠道报文构造一律复用本机已验证的 `totorosir-workbuddy-score` 纯函数实现，禁止另造平行协议逻辑；确需新增 Web 服务、数据库与前端模块时，已在本设计文档各节写明现有 CLI 不可直接复用的具体原因。
2. **保持整洁**：接口定义、目录结构、SQLite 表结构与前后端代码保持职责单一、命名一致清晰，不引入或遗留冗余字段、死代码和临时补丁。
3. **架构清晰、拒绝过度设计**：采用单进程 FastAPI + 标准库 `sqlite3` + 内置 `asyncio` 后台循环调度 + React SPA 静态托管的最简直接方案，不引入 Redis、Celery、Alembic 或多余抽象层。
4. **测试克制**：测试仅覆盖多用户权限隔离、凭据加密与 Refresh Token 轮换、幂等签到与旅行闭环状态机、失效单次告警四条核心路径，不堆砌防御性安全探测与极端边界冗余用例。
5. **调研有据**：严格依据已核对的参考代码真实行为（如双域名规则与 `User-Agent` 会话绑定）编码，文档与代码不一致处一律以代码现状为准。

### 文档与代码差异

目标仓库 `/Users/ziggy/Documents/projects/Myworkspace/workbuddy-auto` 当前为空目录；只读核对协议参考来源 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score` 时发现以下 2 处文档与代码不一致，后续实施均以实际代码行为为准：

1. **登录态格式与认证域名规则不一致**
   - **冲突位置**：文档 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score/references/api-spec.md` 第 1 节（第 9~25 行）与第 2 节（第 29~36 行）对比代码 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score/scripts/rt_auth.py`（`BILLING_BASE`，第 67 行；`_load_local_rt`，第 147~171 行）及 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score/scripts/web_auth.py`（`CHECKIN_DOMAINS`，第 61 行；`_headers` 与 `probe_domains`，第 439~503 行）。
   - **具体差异**：`api-spec.md` 声称登录态为“明文 JSON 文件”、所有非旅行接口“必须用登录态域名（实测值 `www.codebuddy.cn`），不要硬编码”，且认证头固定为 `Authorization: Bearer <auth.accessToken>`；实际代码中：① 新版客户端登录态已变为 `$wbEncrypted` AES-256-GCM 加密信封；② `rt_auth.py` 硬编码 `BILLING_BASE = "https://www.codebuddy.cn/v2"`；③ `web_auth.py` 支持 `Cookie` 与 `Bearer` 两种模式，必须在 `["https://www.workbuddy.cn", "https://www.codebuddy.cn"]` 双域名间探测，且强制回放会话创建时的 `User-Agent`、`Origin`、`Referer` 与 `X-Client-Platform: web`。
   - **来源提交**：来源提交未查到（本地 `.agents` 仓库仅包含初始批量导入提交 `d9c2ce539d56d83276db6221a2bf5f5523c29442`，作者 `shenziggy0`，日期 `2026-10-31 00:38:09 +0800`，摘要 `导入现有技能（12 个）`；导入时该差异已存在，上游技能演进提交历史未保留）。
   - **类型**：文档过期（`SKILL.md` 第十二节版本记录表明 3.1.0 与 3.1.7 升级了加密信封与 B/C 通道代码，但 `references/api-spec.md` 第 1~2 节未同步更新）。

2. **推送模块脚本命名与调用入口不一致**
   - **冲突位置**：文档 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score/SKILL.md` 第五节（第 138 行）、第十一节（第 207 行）与第十二节（第 273 行）对比代码 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score/scripts/push_notify.py`（`push_send`，第 329~383 行）与 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score/scripts/push_message.py`（第 1~45 行）及 `scripts/web_auth.py`（`_import_push`，第 523~530 行）。
   - **具体差异**：`SKILL.md` 第五节和第十一节指引使用 `scripts/push_notify.py`，第十二节版本说明又写“新增 `scripts/push_message.py`（12 渠道推送，原样复用）”；实际 `scripts/` 目录下同时并存 `push_notify.py` 与 `push_message.py` 两份实现，`web_auth.py` 导入的是 `push_message`，而 `push_notify.py` 提供了支持直接传入内存字典 `config={"channels": ...}` 的 `push_send` 纯函数接口。本系统复用 `push_notify.py` 的渠道构建器与 `push_send` 契约，避免冗余双实现。
   - **来源提交**：来源提交未查到（同上，本地 `.agents` 仓库在初始导入提交 `d9c2ce539d56d83276db6221a2bf5f5523c29442` 时两份脚本与文档表述即已并存，上游历史未保留）。
   - **类型**：文档过期。

## 2. 接口改动

目标仓库为全新服务，无历史对外接口，**无既有接口兼容性破坏**。现有 CLI 脚本不提供任何 HTTP 服务或租户隔离 API，因此需新增以下 RESTful JSON 接口（除登录、注册与系统初始化状态接口外，其余均要求请求头携带 `Authorization: Bearer <panel_jwt>`；所有响应严禁包含 WorkBuddy 明文令牌、Cookie 或推送密钥明文）。

### 2.1 面板认证与初始化接口（`/api/auth`）

| 方法 | 路径 | 入参 | 出参（HTTP 200） | 错误码 |
|---|---|---|---|---|
| GET | `/api/auth/bootstrap-status` | 无 | `{"initialized": bool}`（`users` 表为空时 `false`） | `500` 数据库异常 |
| POST | `/api/auth/register` | `{"username": str, "password": str, "invite_code"?: str}` | `{"token": str, "user": {"id": int, "username": str, "role": "admin"\|"member"}}` | `400` 参数不合法或邀请码无效/已过期/已使用；`403` 非首用户且未提供邀请码；`409` 用户名已存在 |
| POST | `/api/auth/login` | `{"username": str, "password": str}` | `{"token": str, "user": {"id": int, "username": str, "role": str}}` | `401` 用户名或密码错误；`403` 账号已被管理员停用 |
| GET | `/api/auth/me` | 无（Bearer JWT） | `{"id": int, "username": str, "role": str, "daily_checkin_time": str}` | `401` 未登录或令牌失效；`403` 账号已停用 |
| PUT | `/api/auth/password` | `{"old_password": str, "new_password": str}` | `{"ok": true}` | `400` 新密码长度不足（<8）；`401` 旧密码错误 |

### 2.2 看板与 WorkBuddy 多账号管理接口（`/api/dashboard`、`/api/accounts`）

所有查询与变更均强制限定 `user_id = current_user.id`。

| 方法 | 路径 | 入参 | 出参（HTTP 200） | 错误码 |
|---|---|---|---|---|
| GET | `/api/dashboard/summary` | 无 | `{"total_accounts": int, "checked_in_today": int, "unchecked_today": int, "abnormal_accounts": int, "total_credits": int, "traveling_accounts": int}` | `401` 未授权 |
| GET | `/api/accounts/auth-snippet` | 无 | `{"console_script": str, "bookmarklet": str, "login_url": "https://www.workbuddy.cn"}`（直接复用 `templates/auth-snippet.js` 内容） | `401` 未授权 |
| GET | `/api/accounts` | Query：`group_tag?: str`、`keyword?: str` | `{"items": [AccountItem]}`（含 `id`、`alias`、`group_tag`、`auth_channel`、`credential_masked`、`enabled`、`travel_auto`、`preferred_location_id`、`health_status`、`last_error`、`snapshot`、`next_travel_check_at`、`updated_at`） | `401` 未授权 |
| POST | `/api/accounts` | `{"alias": str, "group_tag"?: str, "auth_channel": "rt"\|"web", "raw_credential": str, "travel_auto": bool, "preferred_location_id"?: int\|null}` | `AccountItem`（入库前调用上游只读状态接口完成校验并拉取首次快照） | `400` 凭据格式无法解析或上游鉴权校验不通过（返回脱敏原因）；`401` 未授权 |
| PATCH | `/api/accounts/{id}` | `{"alias"?: str, "group_tag"?: str, "raw_credential"?: str, "enabled"?: bool, "travel_auto"?: bool, "preferred_location_id"?: int\|null}` | `AccountItem`（若更新 `raw_credential` 则重新校验并重置 `health_status='healthy'`） | `400` 新凭据校验失败；`404` 账号不存在或不属于当前用户 |
| DELETE | `/api/accounts/{id}` | Path：`id` | `{"ok": true}` | `404` 账号不存在或不属于当前用户 |
| POST | `/api/accounts/{id}/run` | `{"action": "refresh"\|"checkin"\|"travel"\|"all"}` | `{"account": AccountItem, "results": [{"task_type": str, "result_status": "ok"\|"skipped"\|"failed", "points_delta": int\|null, "message": str}]}` | `404` 账号不存在；`409` 该账号当前有任务正在执行 |
| POST | `/api/accounts/run-all` | `{"action": "refresh"\|"checkin"\|"travel"\|"all"}` | `{"accepted": true, "queued_count": int}`（后台异步带抖动顺序执行） | `401` 未授权 |
| GET | `/api/accounts/{id}/logs` | Query：`limit?: int = 30` | `{"items": [{"id": int, "trigger_source": str, "task_type": str, "result_status": str, "points_delta": int\|null, "message": str, "created_at": str}]}` | `404` 账号不存在或不属于当前用户 |

### 2.3 个人调度与推送设置接口（`/api/settings`）

| 方法 | 路径 | 入参 | 出参（HTTP 200） | 错误码 |
|---|---|---|---|---|
| GET | `/api/settings` | 无 | `{"daily_checkin_time": "HH:MM", "notify_on_summary": bool, "notify_on_error": bool, "channels": MaskedChannelsDict}`（敏感字段回显为 `"******"` + 末 4 位） | `401` 未授权 |
| PUT | `/api/settings` | `{"daily_checkin_time": "HH:MM", "notify_on_summary": bool, "notify_on_error": bool, "channels": ChannelsInputDict}`（对值仍为掩码占位符的字段保留数据库原密文） | 同 `GET /api/settings` | `400` 时间格式非法（非 `00:00`~`23:59`）或渠道必填字段缺失 |
| POST | `/api/settings/push-test` | `{"channel"?: str}`（省略则测试所有已启用渠道） | `{"results": [{"channel": str, "status": "ok"\|"failed"\|"unconfigured", "http_code": int\|null, "detail": str}]}` | `400` 未配置任何可用渠道 |

### 2.4 管理员接口（`/api/admin`，仅 `role == 'admin'`）

| 方法 | 路径 | 入参 | 出参（HTTP 200） | 错误码 |
|---|---|---|---|---|
| GET | `/api/admin/users` | 无 | `{"items": [{"id": int, "username": str, "role": str, "is_active": bool, "account_count": int, "abnormal_count": int, "created_at": str}]}`（不含他人账号别名、快照与凭据） | `403` 非管理员 |
| POST | `/api/admin/users` | `{"username": str, "password": str, "role"?: "member"\|"admin"}` | `{"id": int, "username": str, "role": str, "is_active": true}` | `403` 非管理员；`409` 用户名已存在 |
| PATCH | `/api/admin/users/{id}` | `{"is_active"?: bool, "reset_password"?: str}` | `{"ok": true}` | `400` 禁止停用最后一个活跃管理员或停用自身；`403` 非管理员；`404` 用户不存在 |
| GET | `/api/admin/invites` | 无 | `{"items": [{"id": int, "code": str, "used_by_username": str\|null, "expires_at": int\|null, "created_at": str}]}` | `403` 非管理员 |
| POST | `/api/admin/invites` | `{"expires_in_hours"?: int = 72, "count"?: int = 1}` | `{"codes": [str]}` | `400` `count` 超出 1~20 范围；`403` 非管理员 |
| DELETE | `/api/admin/invites/{id}` | Path：`id` | `{"ok": true}` | `403` 非管理员；`404` 邀请码不存在 |

### 2.5 上游第三方接口调用边界（纯客户端复用，无改动）

后端 `wb_protocol.py` 严格按白名单调用以下已核对的上游接口：
- `POST https://copilot.tencent.com/v2/plugin/auth/token/refresh`（仅 `rt` 通道换取短效 `accessToken` 与轮换 `refreshToken`）。
- `POST <checkin_base>/v2/billing/meter/checkin-activity-status`（只读状态查询）。
- `POST <checkin_base>/v2/billing/meter/daily-checkin`（幂等签到，`code=10001` 按今日已签跳过处理）。
- `GET https://www.workbuddy.cn/activity/growth/buddy/travel/status`、`GET .../travel/config`、`GET .../energy`（只读旅行状态与配置）。
- `POST https://www.workbuddy.cn/activity/growth/buddy/travel/claim`、`POST .../travel/depart`（仅 `travel_auto=true` 或手动触发旅行时调用，`depart` 前强制确认 `daily_limit_reached == false`）。

## 3. 数据库改动

现有参考脚本无数据库，仅读写单用户 JSON 文件，无法支撑多用户隔离、加密落盘、调度队列查询与执行审计。新建 SQLite 数据库文件 `${DATA_DIR}/workbuddy.db`（启动时执行 `PRAGMA journal_mode=WAL;` 与 `PRAGMA foreign_keys=ON;`）。

### 3.1 建表与索引 DDL

```sql
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    daily_checkin_time TEXT NOT NULL DEFAULT '09:00',
    last_daily_batch_date TEXT,
    notify_on_summary INTEGER NOT NULL DEFAULT 1 CHECK (notify_on_summary IN (0, 1)),
    notify_on_error INTEGER NOT NULL DEFAULT 1 CHECK (notify_on_error IN (0, 1)),
    push_config_enc TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS invite_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    used_at TEXT,
    expires_at INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS wb_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    group_tag TEXT NOT NULL DEFAULT '',
    auth_channel TEXT NOT NULL CHECK (auth_channel IN ('rt', 'web')),
    credential_enc TEXT NOT NULL,
    credential_masked TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    travel_auto INTEGER NOT NULL DEFAULT 1 CHECK (travel_auto IN (0, 1)),
    preferred_location_id INTEGER CHECK (preferred_location_id IS NULL OR preferred_location_id BETWEEN 1 AND 4),
    health_status TEXT NOT NULL DEFAULT 'unknown' CHECK (health_status IN ('healthy', 'auth_expired', 'error', 'unknown')),
    error_notified INTEGER NOT NULL DEFAULT 0 CHECK (error_notified IN (0, 1)),
    last_error TEXT,
    snapshot_json TEXT,
    next_travel_check_at INTEGER,
    last_checkin_date TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_wb_accounts_user_group
    ON wb_accounts(user_id, group_tag);

CREATE INDEX IF NOT EXISTS idx_wb_accounts_travel_due
    ON wb_accounts(enabled, travel_auto, health_status, next_travel_check_at);

CREATE TABLE IF NOT EXISTS task_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES wb_accounts(id) ON DELETE CASCADE,
    trigger_source TEXT NOT NULL CHECK (trigger_source IN ('schedule', 'manual')),
    task_type TEXT NOT NULL CHECK (task_type IN ('checkin', 'travel', 'refresh')),
    result_status TEXT NOT NULL CHECK (result_status IN ('ok', 'skipped', 'failed')),
    points_delta INTEGER,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_task_logs_account_created
    ON task_logs(account_id, id DESC);
```

### 3.2 迁移与清理要点

- 服务启动时通过 `CREATE TABLE IF NOT EXISTS` 与 `CREATE INDEX IF NOT EXISTS` 幂等初始化。
- 为防止 SQLite 日志无限膨胀，每次写入 `task_logs` 后或每日定时批次结束时，对单个 `account_id` 仅保留最近 200 条记录（`DELETE FROM task_logs WHERE account_id = ? AND id NOT IN (SELECT id FROM task_logs WHERE account_id = ? ORDER BY id DESC LIMIT 200)`）。
- `credential_enc` 与 `push_config_enc` 统一采用 `Fernet`（AES-128-CBC + HMAC-SHA256，密钥由 `APP_SECRET_KEY` 经 HKDF/SHA-256 派生）加密后的 UTF-8 字符串存储。

### 3.3 回滚 DDL

```sql
DROP INDEX IF EXISTS idx_task_logs_account_created;
DROP TABLE IF EXISTS task_logs;
DROP INDEX IF EXISTS idx_wb_accounts_travel_due;
DROP INDEX IF EXISTS idx_wb_accounts_user_group;
DROP TABLE IF EXISTS wb_accounts;
DROP TABLE IF EXISTS invite_codes;
DROP TABLE IF EXISTS users;
```

## 4. 流程图

### 4.1 多用户开户与双通道账号绑定流程

```mermaid
flowchart TD
    openWeb["访问面板登录/注册页"] --> checkInit["GET /api/auth/bootstrap-status"]
    checkInit -->|"initialized = false"| firstAdmin["首个用户直接注册为 admin"]
    checkInit -->|"initialized = true"| hasAccount{"已有面板账号?"}
    hasAccount -->|"是"| doLogin["登录签发面板 JWT"]
    hasAccount -->|"否"| verifyInvite["校验管理员邀请码并原子核销注册为 member"]
    firstAdmin --> doLogin
    verifyInvite --> doLogin

    doLogin --> addWb["点击添加 WorkBuddy 账号"]
    addWb --> chooseChannel{"选择凭据通道"}
    chooseChannel -->|"Refresh Token"| inputRt["粘贴长效令牌 -> 调 copilot.tencent.com 换取 accessToken"]
    chooseChannel -->|"网页会话"| inputWeb["复制运行 auth-snippet.js -> 粘贴 WBAUTH1 或 cURL -> 解析 Cookie/Bearer 与原始 UA"]
    inputRt --> probeStatus["调用只读 checkin-activity-status 校验并采集初始快照"]
    inputWeb --> probeStatus
    probeStatus -->|"校验失败"| rejectSave["返回 HTTP 400 与脱敏错误提示, 不落库"]
    probeStatus -->|"校验通过"| encryptSave["Fernet 加密凭据落入 wb_accounts 并计算 next_travel_check_at"]
```

### 4.2 智能分频调度与单账号执行闭环

```mermaid
flowchart TD
    tick["后台调度协程每 30 秒巡检"] --> checkDaily{"到达活跃用户 daily_checkin_time 且当日未跑批?"}
    checkDaily -->|"是"| iterAccounts["遍历该用户启用账号, 账号间随机 sleep 3~12 秒"]
    iterAccounts --> lockAcc["获取进程内 account_id 互斥锁并解密凭据"]
    checkDaily -->|"否"| checkTravel{"存在 next_travel_check_at <= now 的启用账号?"}
    checkTravel -->|"是"| jitterTravel["随机 sleep 5~20 秒"] --> lockAcc

    lockAcc --> resolveToken{"auth_channel == rt?"}
    resolveToken -->|"是"| refreshRt["刷新换取 accessToken; 若返回新 refreshToken 则立即加密回写"]
    resolveToken -->|"否"| buildWebHdr["构造携带原始 User-Agent 与 Origin 的会话头"]
    refreshRt -->|"刷新失败 / 401"| markExpired["标记 health_status = auth_expired"]
    markExpired --> firstErr{"error_notified == 0 且开启失效告警?"}
    firstErr -->|"是"| sendAlert["按用户独立推送配置发送一次失效告警并置 error_notified = 1"]
    firstErr -->|"否"| writeLog["写入脱敏 task_logs 并释放锁"]
    sendAlert --> writeLog

    refreshRt -->|"成功"| runTasks["按任务类型执行: 每日幂等签到 / 旅行状态检查"]
    buildWebHdr --> runTasks
    runTasks -->|"HTTP 401 / 403"| markExpired
    runTasks -->|"状态正常"| travelFsm{"开启 travel_auto?"}
    travelFsm -->|"是"| checkArrived["若 state == arrived 则 POST claim 领奖并重查; 若 state == idle 且未达每日上限则 POST depart 派出并更新 next_travel_check_at"]
    travelFsm -->|"否"| updateSnap["更新 snapshot_json 与 health_status = healthy, 重置 error_notified = 0"]
    checkArrived --> updateSnap
    updateSnap --> writeLog
    writeLog --> batchDone{"是否为用户每日定时批次末尾?"}
    batchDone -->|"是且开启汇总推送"| sendSummary["聚合该用户名下账号结果发送每日汇总推送"]
```

## 5. 范围边界

- **本次做**：
  - 轻量多用户认证体系：首个注册用户自动成为超级管理员，后续仅限管理员手动开号或生成单次有效、带过期时间的邀请码注册；管理员管理用户启停与密码重置，严格隔离跨用户的 WorkBuddy 账号数据与凭据。
  - 双通道 WorkBuddy 账号接入与凭据加密存储：支持 Refresh Token（自动轮换续期回写）与网页会话（前端内置一键复制 `auth-snippet.js`，后端解析 `WBAUTH1:` / cURL / 裸凭据并绑定原始 `User-Agent` 及双域探测）。
  - 智能分频调度与手动操作：按用户自定义时间带随机延迟批量幂等签到；按旅行 `arrive_at` 动态排期自动完成「先领后派」闭环（受 `daily_limit_reached` 保护）；支持网页端单账号及全量手动立即执行。
  - 现代极简运维控制台前端（React + Vite + Tailwind CSS，支持浅色/深色切换）：顶部汇总指标卡、支持别名与分组标签筛选的账号状态列表、旅行实时倒计时、侧边详情抽屉（当月打卡日历、连续奖励 7/14/28 天下一档缺口、最近执行日志）。
  - 用户级独立推送通知：每个用户独立加密保存飞书、钉钉、企业微信、Telegram、Bark、通用 Webhook 配置，支持测试发送、每日汇总播报与凭据失效单次告警。
  - 本地开发一键启动脚本 `scripts/dev.sh`，以及 FastAPI 静态托管前端构建产物的单容器单端口 `Dockerfile` 与 `docker-compose.yml`。
- **明确不做**：
  - 不读取、扫描或挂载宿主机桌面端 WorkBuddy 客户端文件、进程内存、CDP 端口或 WBIPC 命名管道。
  - 不提供 WorkBuddy 官方账号密码登录或手机短信验证码代登录。
  - 不调用积分兑换、抽奖、开启 Buddy 盲盒等消耗类写接口；不展示积分收支流水（上游无可用只读接口）。
  - 不接入付费短信推送与本机桌面系统弹窗通知（`osascript` / `toast.ps1` / `notify-send`）。
  - 不提供跨用户的 WorkBuddy 账号共享或管理员代看/代操作他人 WorkBuddy 账号的功能。

## 6. 验收标准

- [ ] **首账号超管、邀请制注册与多租户隔离**：在空数据库启动后，第 1 个注册请求无需邀请码即成为 `admin`；第 2 个无邀请码注册请求返回 `403`；使用管理员生成的邀请码可成功注册为 `member`，同一邀请码二次使用返回 `400`；用户 A 与用户 B 各自绑定的 WorkBuddy 账号在列表、详情、手动执行、删除接口上互不可见（跨租户访问返回 `404`），管理员访问 `/api/admin/users` 仅能看到用户的账号计数与异常计数，响应体不含他人账号凭据或快照。
- [ ] **双通道解析、加密落库与 Refresh Token 轮换**：导入 `WBAUTH1:` 授权码、含 `Cookie` 与自定义 `User-Agent` 的 cURL 以及 Refresh Token 均能完成上游只读校验并入库；检查 SQLite `wb_accounts.credential_enc` 与 `users.push_config_enc` 均为 Fernet 密文；`web` 通道回放请求时携带导入时的原始 `User-Agent`；`rt` 通道在上游刷新接口返回新 `refreshToken` 时自动更新数据库密文；检索所有 API 响应与 `task_logs` 无明文 Token 或完整 Cookie。
- [ ] **幂等签到与派猫猫旅行自动闭环**：当上游状态为 `today_checked_in=false` 时执行签到调用 `daily-checkin` 并更新状态，已签或返回 `code=10001` 时记为 `skipped` 不报错；当开启 `travel_auto` 且状态为 `arrived` 时自动先调用 `claim` 领取积分，随后若 `state == 'idle'` 且 `daily_limit_reached == false` 则自动调用 `depart` 派出并将 `next_travel_check_at` 设为返回的 `arrive_at`，若 `daily_limit_reached == true` 则跳过 `depart` 写请求并记录原因。
- [ ] **失效状态标记与防重复告警**：当上游返回 HTTP `401`/`403` 或 `rt` 刷新返回非 `0` 错误时，账号 `health_status` 更新为 `auth_expired`；若用户开启了失效告警并配置了推送渠道，仅在首次进入 `auth_expired` 时发送 1 次告警通知，凭据修复前再次失败不重复发送告警。
- [ ] **前端控制台与单端口交付可用**：`frontend` 执行生产构建零报错产出静态资源；单进程启动 FastAPI 后通过单一端口即可访问完整 Web 界面（汇总卡片、标签过滤、双通道引导弹窗含 `auth-snippet.js` 一键复制、旅行倒计时、侧边当月打卡日历与日志抽屉、推送配置测试发送、管理员团队管理页）；`scripts/dev.sh` 与 `Dockerfile` / `docker-compose.yml` 路径与环境变量一致可用。

## 7. 影响面

- **受影响的仓库与模块**：仅影响新建仓库 `/Users/ziggy/Documents/projects/Myworkspace/workbuddy-auto` 内的文件；对本机已安装的 `/Users/ziggy/.agents/skills/totorosir-workbuddy-score` 与 `/Users/ziggy/.agents/skills/wb-gas-station-wbipc-checkin` 零修改、零运行时耦合（不读写 `~/.workbuddy/` 目录，避免与用户本机 CLI 技能争抢或覆盖 `checkin-rt.json`）。
- **上游服务与合规影响**：每个托管账号每天仅产生 1 次定时签到组合请求及最多 1~2 次旅行领取/派遣请求，且批处理账号之间强制加入 3~20 秒随机抖动延迟，请求频率极低；但同一 Refresh Token 若在多处并发刷新可能触发上游旧令牌失效，因此同一 WorkBuddy 账号采用 `rt` 通道托管到本系统后，应避免同时在其他脚本中使用旧 `checkin-rt.json` 重复刷新。
- **性能与存储影响**：单进程 `uvicorn` + SQLite `WAL` 在百级托管账号规模下内存占用低于 100MB，日志表按单账号保留最近 200 条自动裁剪，磁盘占用稳定在数 MB 以内。
- **安全影响**：所有凭据落盘均加密，密钥文件 `${DATA_DIR}/.secret_key` 权限设为 `0600`；一旦丢失 `APP_SECRET_KEY` 或 `.secret_key` 文件，已存凭据将无法解密，需各用户重新导入凭据。

## 8. 回滚方案

- **触发回滚的条件**：
  - 上游 WorkBuddy 接口鉴权协议发生不兼容变更（例如强制校验设备指纹签名或废弃当前刷新端点），导致托管账号大面积异常报错。
  - 发现后台自动调度引发预期外的重复请求或错误推送。
- **开关与降级手段（无需停机）**：
  - 单账号级降级：用户在看板将指定账号关闭 `travel_auto`（仅保留签到）或将 `enabled` 置为关闭（停止一切自动任务）。
  - 用户级降级：管理员在团队管理页停用异常面板用户，或用户在设置页关闭外部推送开关。
  - 全局调度降级：通过环境变量 `SCHEDULER_ENABLED=false` 重启服务，仅保留面板只读查看与手动单次触发，停止所有后台定时任务。
- **代码与服务回滚方式**：
  - 本项目为全新独立服务，无历史旧版生产流量依赖。若需彻底下线回滚，直接执行 `docker compose down`（或停止本地 `uvicorn` 进程）即可完全恢复至部署前状态，不影响本机原有的 WorkBuddy 桌面客户端及本地 CLI 技能。
  - 若后续版本迭代需要回退数据库结构，在备份 `${DATA_DIR}/workbuddy.db` 后按第 3.3 节回滚 DDL 清理新增表或直接恢复备份的 `.db` 与 `.secret_key` 文件。
