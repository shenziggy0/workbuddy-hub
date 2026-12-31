# 设计文档：WorkBuddy 桌面客户端（Tauri v2）与本地 CodeBuddy / WorkBuddy 切号系统

- 日期：2026-12-31
- 状态：草稿

## 1. 需求理解

当前 `workbuddy-auto` 仅提供 Web 看板与 Docker 部署形态，用户在本机使用 WorkBuddy 桌面端和 CodeBuddy CLI 时，无法在看板内直接管理并切换本机登录账号，也缺少开箱即用的本地后台常驻托盘能力。
本次需求在现有仓库内新增 macOS 桌面应用（基于 Tauri v2），完整复用现有 React 网页看板的全部功能（多账号管理、自动签到、猫猫旅行闭环、消息推送），并新增两大核心能力：
1. **本地一体 + 可选连远端双模式**：默认通过 PyInstaller 打包的 FastAPI Sidecar 在本地免登运行、菜单栏常驻保活签到；同时支持在设置中切换连接远端 Docker 部署的 `workbuddy-auto` 服务器。
2. **本机 CodeBuddy / WorkBuddy 账号双向打通与一键切号**：支持一键读取本机当前登录态导入看板，以及从看板内任意 RT 通道账号一键切换本机 WorkBuddy 或 CodeBuddy 登录态（含自动刷新 Token、备份回滚、WorkBuddy 进程检测与重启、菜单栏快捷切号）。

**关键假设与待确认事项**：
- 假设 1：经本机实测，macOS 上两类客户端均采用明文 JSON 存储登录态，未强绑系统 Keychain：
  - WorkBuddy：`~/.workbuddy/auth/workbuddy-desktop.info`（顶层键：`auth`、`account`、`accounts`、`allAccounts`）
  - CodeBuddy：`~/Library/Application Support/CodeBuddyExtension/Data/Public/auth/Tencent-Cloud.coding-copilot.info`（顶层键：`account`、`auth`、`accounts`）
- 假设 2：本地 Sidecar 与现有 Web/Docker 后端共用同一套 `backend/app/` 代码，本地模式数据默认存放在 `~/Library/Application Support/workbuddy-auto/`，不影响仓库内开发数据与远端部署。
- 假设 3：仅 `auth_channel == "rt"`（含本机导入与官方插件 OAuth 登录）的账号具备插件端 `refreshToken`，可支持本机切号；`auth_channel == "web"`（Cookie/Bearer 网页会话）不支持本机切号。
- 待确认事项：对于通过「手动粘贴纯 RT 字符串」或「网页 OAuth」新增、未曾从本机 `.info` 导入过的 RT 账号，上游 `POST /v2/plugin/auth/token/refresh` 响应是否返回完整 `account` 对象（如 `uid`、`nickname`、`uin`）需在实施阶段实测验证；若上游刷新响应不包含 `account` 字段，则需补齐官方用户信息查询或提示先完成一次本机导入/兼容降级写入。

**后续开发必须遵守的设计与开发原则**：
1. **优先复用**：前端直接复用现有 `frontend/` React 看板，后端直接复用 `backend/app/` 现有路由、调度器、加密与 `wb_protocol.py`；本地切号所需的 Token 刷新扩展现有 `exchange_refresh_token`，不另起平行协议实现。
2. **保持整洁**：桌面壳代码集中放置在独立目录 `desktop/`（`src-tauri/`），路径解析、进程控制与原子写文件职责单一，不向现有 Web/Docker 逻辑渗入平台特定分支。
3. **架构清晰、拒绝过度设计**：采用 Tauri v2 + Python Sidecar + 现有 SQLite 的最简直接方案，不引入独立桌面数据库、消息队列或 Electron 重型运行时；仅保留最小限度的平台路径函数以便后续扩展 Windows。
4. **测试克制**：测试仅覆盖本地免登开关与回环限制、`desktop-auth-bundle` 权限隔离与 RT 轮换落库、本机 `.info` 原子写入与备份回滚三条核心路径，不堆砌冗余边界用例。
5. **调研有据**：本文档所有路径、路由、表结构与本机登录态文件格式均已对照仓库源码与本机目录实测核对。

### 文档与代码差异

只读核对既有设计文档与当前仓库代码时发现以下 1 处不一致，本次设计均以实际代码为准：

1. **账号导入接口与看板汇总字段不一致**
   - **冲突位置**：文档 `docs/design/0001-workbuddy-multi-account-web-dashboard.md` 第 2.2 节（第 51~56 行）对比代码 `backend/app/routers/accounts.py`（`dashboard_summary` 第 63~127 行、`oauth_start` 第 130~135 行、`oauth_poll` 第 138~180 行）。
   - **具体差异**：设计文档 0001 记录了 `GET /api/accounts/auth-snippet` 且 `GET /api/dashboard/summary` 未包含 `expiring_48h_credits`；实际代码中不存在 `/api/accounts/auth-snippet`，改为提供官方插件 OAuth 接口 `POST /api/accounts/oauth/start` 与 `POST /api/accounts/oauth/poll`，且 `dashboard_summary` 额外返回 `expiring_48h_credits`。
   - **来源提交**：`1e366806efa0367b56d1bac521088a6214f73369`，作者 `shenziggy0`，日期 `2026-12-30 00:56:15 +0800`，摘要 `初始化 workbuddy-hub 多账号自动签到与运维看板`（该提交同时初始化了设计文档 0001 与实际代码，实现阶段直接演进为 OAuth 登录并补充了 48 小时过期积分汇总，文档未回写）。
   - **类型**：文档过期。

## 2. 接口改动

现有 Web 与 Docker 部署的所有 `/api/*` 接口保持 100% 向后兼容。新增接口分为后端 HTTP 接口（供本地 Sidecar 与远端服务器共用）和桌面端 Tauri IPC 命令（仅本机运行）。

### 2.1 后端新增与扩展 HTTP 接口（`backend/app/`）

现有接口均面向 Web 面板展示且严格禁止返回明文凭据，无法满足「本地免登」与「向桌面端下发最新可写入 `.info` 的认证包」两个需求，因此最小化新增 2 个接口并向后兼容扩展 2 个已有接口：

| 方法 | 路径 | 鉴权 | 入参 | 出参（HTTP 200） | 错误码与兼容性 |
|---|---|---|---|---|---|
| POST | `/api/auth/local-bootstrap` | 无需 JWT；仅当环境变量 `LOCAL_AUTO_LOGIN=true` 且客户端 IP 为回环地址（`127.0.0.1` / `::1`）时启用 | 无 | `{"token": str, "user": {"id": int, "username": str, "role": "admin"}}`（若 `users` 表为空则自动创建默认本地管理员 `local` 并签发 JWT；否则为首个活跃管理员签发 JWT） | `404` 未开启本地免登（Web/Docker 默认关闭）；`403` 非本机回环请求。不影响现有登录/注册流程 |
| POST | `/api/accounts/{id}/desktop-auth-bundle` | Bearer JWT（强制校验 `user_id == current_user.id`） | 无 | `{"account_id": int, "alias": str, "auth": {"accessToken": str, "refreshToken": str, "expiresIn": int\|null, "refreshExpiresIn": int\|null, "tokenType": str, "domain": str, "lastRefreshTime": int, "expiresAt": int\|null, "refreshExpiresAt": int\|null}, "account": dict\|null, "accounts": list\|null, "all_accounts": list\|null}` | `400` 非 `rt` 通道账号不支持本地切号；`401` 未登录或上游 RT 已失效（同步置 `health_status='auth_expired'`）；`404` 账号不存在或不属于当前用户；`502` 上游刷新临时异常 |
| POST | `/api/accounts`（扩展） | Bearer JWT | 复用现有 `CreateAccountReq`，新增可选字段 `local_account_meta?: dict \| null` | 同现有 `AccountItem` | 完全向后兼容；传入 `local_account_meta` 时与 `rt` 一同加密存入 `credential_enc` |
| PATCH | `/api/accounts/{id}`（扩展） | Bearer JWT | 复用现有 `UpdateAccountReq`，新增可选字段 `local_account_meta?: dict \| null` | 同现有 `AccountItem` | 完全向后兼容；不传该字段时保留原 `local_account_meta` |

**协议层复用扩展（`backend/app/wb_protocol.py`）**：
- 保留现有 `exchange_refresh_token(rt, client)` 签名不变，内部委托给新提取的 `exchange_refresh_token_full(rt, client)`，后者完整返回上游 `data` 中的 `accessToken`、`refreshToken`、`expiresIn`、`refreshExpiresIn`、`domain`、`tokenType`、`sessionState` 与轮换标记。
- 当 `POST /api/accounts/{id}/desktop-auth-bundle` 触发 RT 轮换时，立即将新 `rt`（及保留的 `local_account_meta`）加密写回 `wb_accounts.credential_enc` 并更新 `credential_masked`，确保看板与本机客户端的 RT 始终同步。

**CORS 与 Sidecar 绑定（`backend/app/config.py`、`backend/app/main.py`）**：
- `Settings` 新增可选配置：`local_auto_login: bool`（默认 `False`，环境变量 `LOCAL_AUTO_LOGIN`）与 `cors_origins: list[str]`（环境变量 `CORS_ORIGINS`，桌面 Sidecar 启动时放行 `tauri://localhost` 与 `http://tauri.localhost`；远端部署可按需配置或由桌面端通过 Tauri HTTP 插件/CORS 放行）。

### 2.2 桌面端 Tauri IPC 命令（`desktop/src-tauri/`）

浏览器安全沙箱无法直接读写本机 `~/.workbuddy`、`~/Library/Application Support/CodeBuddyExtension` 及控制本机进程，因此由 Tauri Rust 命令层提供以下本机能力：

| 命令名 | 入参 | 出参 | 说明与错误语义 |
|---|---|---|---|
| `get_desktop_config` | 无 | `{"mode": "local"\|"remote", "local_api_base": str, "remote_url": str, "auto_restart_workbuddy": bool, "launch_at_login": bool}` | 读取桌面配置与当前本地 Sidecar 动态监听地址 |
| `save_desktop_config` | `{"mode": "local"\|"remote", "remote_url": str, "auto_restart_workbuddy": bool, "launch_at_login": bool}` | 同上 | 持久化配置；切换开机自启状态；切至 `local` 模式时确保 Sidecar 已拉起 |
| `get_local_clients_status` | 无 | `{"workbuddy": ClientStatus, "codebuddy": ClientStatus}`（含 `installed`、`auth_file_exists`、`uid`、`nickname`、`expires_at`、`is_running`、`has_backup`） | 只读解析本机两份 `.info` 的非敏感展示字段及进程存活状态 |
| `read_local_client_credential` | `{"target": "workbuddy"\|"codebuddy"}` | `{"refresh_token": str, "suggested_alias": str, "local_account_meta": dict}` | 从本机 `.info` 提取 `auth.refreshToken` 及 `account`/`accounts`/`allAccounts`，供前端调用 `POST /api/accounts` 一键导入 |
| `switch_local_client_account` | `{"target": "workbuddy"\|"codebuddy", "bundle": DesktopAuthBundle, "restart_if_running": bool}` | `{"ok": true, "restarted": bool, "backup_path": str, "active_nickname": str\|null}` | 备份原 `.info` → WorkBuddy 运行中按策略优雅退出（超时返回需手动关闭提示）→ 合并写入临时文件并原子 `rename`（权限 `0600`）→ 若原先运行中则重新拉起 `WorkBuddy.app` |
| `rollback_local_client_auth` | `{"target": "workbuddy"\|"codebuddy"}` | `{"ok": true, "restarted": bool}` | 使用最近一次 `.bak` 备份原子恢复对应 `.info` 文件 |
| `sync_tray_menu` | `{"accounts": [{"id": int, "alias": str, "auth_channel": str}], "workbuddy_uid": str\|null, "codebuddy_uid": str\|null}` | `{"ok": true}` | 更新 macOS 顶部菜单栏托盘中的当前账号显示与快捷切号子菜单 |

### 2.3 前端运行时适配（`frontend/src/api.ts`）

- 新增轻量桌面桥接模块 `frontend/src/desktop.ts`，通过检测 `window.__TAURI_INTERNALS__` 判断是否运行在桌面端。
- `apiRequest` 在普通 Web 浏览器中保持相对路径 `/api/...` 不变；在桌面端根据 `mode` 自动拼接 `local_api_base` 或 `remote_url`。

## 3. 数据库改动

无。

现有 `backend/app/db.py` 中的 `users` 与 `wb_accounts` 表已满足全部需求，无需修改表结构或执行数据迁移：
1. **本机账号元数据存储**：复用 `wb_accounts.credential_enc`（Fernet 加密 JSON 字典），在原有 `{"rt": "..."}` 基础上直接扩展可选键 `local_account_meta`；既零迁移兼容既有 `workbuddy.db`，又避免将 `phoneNumber`、`wechatOpenId`、`uin` 等 PII 明文落库。
2. **本地免登用户**：复用 `users` 表，开启 `LOCAL_AUTO_LOGIN=true` 时自动初始化单条 `role='admin'` 记录，不新增额外配置表。
3. **桌面端专属配置**（运行模式、远端地址、静默重启开关、开机自启）与本机进程和窗口强绑定，存放在桌面端配置目录 `~/Library/Application Support/workbuddy-auto/desktop-config.json`，不侵入后端业务数据库。

## 4. 流程图

```mermaid
flowchart TD
    start["启动 WorkBuddy 桌面 App"] --> loadCfg["读取 desktop-config.json"]
    loadCfg --> modeCheck{"运行模式"}

    modeCheck -->|"local 本地模式"| spawnSidecar["拉起 Python Sidecar (随机本地端口 + LOCAL_AUTO_LOGIN=true)"]
    spawnSidecar --> waitHealth["轮询 GET /api/health 就绪"]
    waitHealth --> localAuth["调用 POST /api/auth/local-bootstrap 免登拿 JWT"]
    localAuth --> renderUI["加载 React 看板并同步菜单栏托盘"]

    modeCheck -->|"remote 远端模式"| checkRemoteToken{"本地是否已有有效 JWT"}
    checkRemoteToken -->|"有"| renderUI
    checkRemoteToken -->|"无"| remoteLogin["展示原有登录页连远端 POST /api/auth/login"]
    remoteLogin --> renderUI

    renderUI --> action{"用户触发本机操作"}
    action -->|"一键导入本机账号"| readLocal["Tauri 读取本机 .info 提取 RT 与元数据"]
    readLocal --> postAccount["调用 POST /api/accounts 校验并加密入库"]
    postAccount --> renderUI

    action -->|"一键切号 (主窗口或菜单栏)"| fetchBundle["调用 POST /api/accounts/:id/desktop-auth-bundle"]
    fetchBundle --> refreshRt["后端刷新上游 RT 并将轮换后的新 RT 写回数据库"]
    refreshRt --> backupInfo["Tauri 备份原 .info 为 .bak"]
    backupInfo --> targetCheck{"目标客户端"}

    targetCheck -->|"WorkBuddy 且正在运行"| quitWb["弹窗确认或静默优雅退出 WorkBuddy.app"]
    quitWb --> atomicWrite["原子写入新 .info (tmp + rename, 0600)"]
    atomicWrite --> relaunchWb["重新拉起 WorkBuddy.app"]
    relaunchWb --> refreshTray["刷新看板与菜单栏状态"]

    targetCheck -->|"CodeBuddy 或 WorkBuddy 未运行"| atomicWriteDirect["原子写入新 .info (tmp + rename, 0600)"]
    atomicWriteDirect --> refreshTray
```

## 5. 范围边界

- **本次做**：
  - 在 `desktop/` 目录搭建 Tauri v2（macOS）桌面壳，集成现有 `frontend/` React 看板构建产物，打包 `.app` / `.dmg`。
  - 通过 PyInstaller 将现有 `backend/` 打包为 macOS Sidecar 二进制（开发期支持直连本地 `uvicorn` 热重载），实现本地一体运行与免登。
  - 在设置页支持「本地模式 / 远端服务器模式」切换，切换后看板数据读写指向对应后端。
  - 实现本机 WorkBuddy 与 CodeBuddy 登录态检测、一键导入看板、从看板（仅 RT 通道）一键切号、写入前自动备份与一键回滚。
  - 实现 WorkBuddy.app 运行中检测与「默认弹窗确认退出并重启 + 设置项免确认自动重启」机制；CodeBuddy CLI 写入后提示新会话生效。
  - 实现 macOS 顶部菜单栏托盘常驻（关窗隐藏后台保活签到、显示当前本机账号、快捷切号、一键全员签到、开机自启）。
  - Rust 本机路径解析层预留平台函数封装，便于后续扩展 Windows。
- **明确不做**：
  - 不做通用多标签网页浏览器（无地址栏、书签、历史、扩展或内嵌隔离登录抓 Cookie 浏览器）。
  - 本次不交付 Windows / Linux 安装包与跨平台构建流水线。
  - 不支持将网页 Cookie 通道（`auth_channel == "web"`）账号切换至本地 WorkBuddy / CodeBuddy 客户端。
  - 不修改、不清理、不迁移 `~/.workbuddy/user-<uid>-personal/` 历史聊天与个人工作区目录，也不改动 `~/.codebuddy/projects/` 等业务数据。
  - 不实现多账户同时多开多个 WorkBuddy 桌面实例。

## 6. 验收标准

- [ ] **本地一体免登与全功能复用**：在未手动启动后端的 macOS 环境下双击启动桌面 App，应用自动拉起本地 Sidecar、免登进入看板，账号列表、手动/定时签到、猫猫旅行、推送配置等现有功能均可用，且数据持久化在 `~/Library/Application Support/workbuddy-auto/`。
- [ ] **远端模式切换**：在设置中切换为远端 `workbuddy-auto` 地址并登录后，看板展示远端账号列表且可正常执行签到操作；切回本地模式后恢复本地数据。
- [ ] **本机导入与双向切号**：
  - 点击「导入本机 WorkBuddy / CodeBuddy」可正确读取当前 `.info` 的 RT 与账号元数据并入库，无需手动抓包。
  - 对看板内 RT 通道账号点击「切到 WorkBuddy」或「切到 CodeBuddy」，后端刷新 RT 并返回认证包，本机对应 `.info` 被原子更新且权限保持 `0600`，同时生成 `.bak` 备份；若上游发生 RT 轮换，数据库内 RT 同步更新。
  - 对网页 Cookie 通道账号，界面切号按钮置灰并提示原因，直接调用 `POST /api/accounts/{id}/desktop-auth-bundle` 返回 `400`。
- [ ] **WorkBuddy 进程重启与回滚**：
  - `WorkBuddy.app` 运行中执行切号时，默认弹窗确认；确认后旧进程退出、写入新 `.info` 并自动重新拉起，界面显示已切换至目标账号；开启「免确认自动重启」后直接执行不弹窗。
  - 点击「恢复上次备份」可将 `.info` 还原至切号前状态。
- [ ] **菜单栏常驻与托盘快捷操作**：关闭主窗口后进程驻留 macOS 顶部菜单栏，本地定时调度持续生效；菜单栏可查看当前本机账号、一键切换 RT 账号、触发全员签到、重新打开主窗口与彻底退出（退出时同步终止本地 Sidecar 进程，无僵尸进程残留）。
- [ ] **核心自动化测试通过**：
  - 后端 pytest 新增用例验证：`LOCAL_AUTO_LOGIN=false` 时 `/api/auth/local-bootstrap` 返回 `404`；`LOCAL_AUTO_LOGIN=true` 时仅回环请求可免登；`/api/accounts/{id}/desktop-auth-bundle` 校验跨用户隔离（404）、非 RT 账号拦截（400）及 RT 轮换同步写回。
  - Rust 单元测试验证：`.info` 合并序列化、备份创建、临时文件原子替换与回滚逻辑正确。

## 7. 影响面

- **受影响模块**：
  - 后端：`backend/app/config.py`、`backend/app/main.py`、`backend/app/wb_protocol.py`、`backend/app/routers/auth.py`、`backend/app/routers/accounts.py`（均为向后兼容增量改动）。
  - 前端：`frontend/src/api.ts`、`frontend/src/types.ts`、`frontend/src/App.tsx` 及账号卡片/设置页组件（新增桌面能力入口，普通浏览器访问自动隐藏本机切号与模式切换控件）。
  - 新增目录：`desktop/`（Tauri v2 配置、Rust 源码、托盘图标、Sidecar 打包脚本）。
- **兼容性影响**：
  - 现有 `./scripts/dev.sh` 与 `docker compose up -d --build` 部署方式完全不受影响；浏览器访问 Web 版时不暴露任何桌面端专属 UI。
- **性能与资源影响**：
  - Tauri v2 使用 macOS 系统 WebView，主窗口关闭隐藏到菜单栏后仅保留 Rust 壳 + 本地 FastAPI Sidecar，常驻内存可控；Sidecar 仅在 `local` 模式下运行，切至 `remote` 模式时可停止本地 Sidecar 释放资源。
- **安全影响**：
  - `LOCAL_AUTO_LOGIN` 默认严格为 `false`，且仅接受回环来源地址，杜绝远端公网部署被绕过登录。
  - `POST /api/accounts/{id}/desktop-auth-bundle` 返回敏感 `accessToken` 与 `refreshToken`，必须受 JWT 鉴权保护且严禁写入访问日志或 `task_logs`；连接远端服务器时要求使用 HTTPS。
  - 本机 `.info` 写入与 `.bak` 备份强制设置 `0600` 文件权限，防止同机其他用户读取。

## 8. 回滚方案

- **代码与构建回滚**：
  - 桌面端独立位于 `desktop/` 目录，后端与前端改造均为向后兼容增量；若桌面版出现阻断缺陷，直接 `git revert` 对应提交即可完全回退，不影响现有 Web 与 Docker 服务。
- **开关与降级手段**：
  - 后端若怀疑本地免登或切号接口异常，可通过保持 `LOCAL_AUTO_LOGIN=false`（默认值）立即关闭免登能力；用户可随时回退至浏览器访问 Web/Docker 看板。
  - 若 WorkBuddy / CodeBuddy 上游客户端升级改变了 `.info` 文件路径或加密格式（例如迁移为加密信封），桌面端读取失败时直接降级提示「本机客户端登录态格式暂不兼容」，不影响看板签到与远端连接功能。
- **本机客户端数据回滚**：
  - 每次切号前自动将原 `.info` 备份至同目录 `.workbuddy-auto.bak`（权限 `0600`）；切号异常时用户可通过界面「恢复上次备份」按钮或手动执行 `mv <file>.workbuddy-auto.bak <file>` 一键恢复原登录态。
- **触发回滚条件**：
  - 切号导致 WorkBuddy 或 CodeBuddy 反复掉登录、配置损坏或无法启动。
  - 本地 Sidecar 异常退出导致定时签到静默中断，或退出桌面 App 后残留孤儿 Python 进程占用端口。
  - 出现 `LOCAL_AUTO_LOGIN` 在非本地环境下被误触发的安全问题。
