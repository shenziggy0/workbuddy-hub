# WorkBuddy 多账号签到与运维看板

集中托管多个 WorkBuddy 账号：每天自动签到、自动完成「派猫猫旅行」闭环，并把结果推送到你的消息渠道。提供三种使用方式：

- **桌面端（macOS / Windows）**：内置后端，打开即用，可一键切换本机 WorkBuddy / CodeBuddy 的登录账号。
- **Docker 部署**：在自己的服务器上运行，多人共用，各自只看得到自己的账号。
- **本地开发**：前后端热重载，适合改代码。

> 本项目是非官方工具，与腾讯及 WorkBuddy、CodeBuddy 官方无关。请只托管你本人或已获授权的账号，并自行遵守相关服务条款。

## 功能

- **多用户**：第一个注册的账号自动成为管理员；之后只能由管理员开号，或凭邀请码注册。每个用户只能看到和操作自己的账号。
- **两种接入方式**：
  - Refresh Token（RT）：自动续期，令牌轮换后自动保存。推荐用「官方一键登录」获取。
  - 网页会话：粘贴 `WBAUTH1:` 授权码，或浏览器开发者工具里的 `Copy as cURL`。
- **自动签到**：按每个用户设定的时间批量执行，账号之间随机间隔 3–12 秒。当天已签到的会自动跳过。
- **派猫猫旅行**：到达后自动领取奖励，未达每日上限时自动再次派出，并在到达时间点自动检查。
- **消息推送**：支持飞书、钉钉、企业微信、Telegram、Bark 和通用 Webhook。每天推送签到汇总，凭证失效时告警一次。
- **安全存储**：账号凭证和推送密钥用 Fernet 加密后存入 SQLite，界面上只显示脱敏后的内容。

## 桌面端

### 安装

从 [Releases](https://github.com/shenziggy0/workbuddy-hub/releases) 下载对应系统的安装包。

**macOS**

1. 下载 `.dmg`，打开后把 **WorkBuddy Auto** 拖进「应用程序」。
2. 安装包仅支持 Apple Silicon（M 系列芯片），且未经 Apple 公证。首次打开若提示无法验证开发者，请到「系统设置 → 隐私与安全性」，点击「仍要打开」。

**Windows**

1. 下载 `.exe` 安装包并运行。若 SmartScreen 提示未知发布者，选择「更多信息」→「仍要运行」。
2. 需要 Windows 10 或更高版本，以及系统自带的 WebView2（Windows 11 通常已预装）。

也可以自己构建，见下文「从源码构建桌面端」。

### 使用

- 打开后自动启动内置后端并直接进入看板，不需要登录。数据保存在：
  - macOS：`~/Library/Application Support/workbuddy-auto/`
  - Windows：`%APPDATA%\workbuddy-auto\`
- 关闭窗口后应用留在托盘，定时签到继续运行。托盘菜单里可以：
  - 查看本机 WorkBuddy 和 CodeBuddy 当前登录的账号
  - 一键切换账号
  - 给全部账号签到
  - 重新打开主窗口
  - 彻底退出（同时关闭内置后端）
- 在「推送与调度 → 桌面端」可以开启开机自启（启动后只驻留托盘）。

### 本机切号

在账号列表中点击「切到 WorkBuddy」或「切到 CodeBuddy」，即可把本机客户端切换为该账号：

- 只有 RT 账号可以切换。网页会话账号没有 Refresh Token，按钮会置灰。
- WorkBuddy 正在运行时，默认先弹窗确认，然后依次退出、写入、重新打开。开启「切号时直接重启 WorkBuddy，不再确认」后不再弹窗。
- CodeBuddy 不需要重启，新开一个会话后生效。
- 每次切换前会把原来的登录文件备份为同目录下的 `.workbuddy-auto.bak`。macOS 上权限为 `0600`。出问题时点击「恢复上次备份」即可还原。
- 导入本机账号时会刷新令牌，并把新令牌写回该客户端，避免看板和客户端各拿一份旧登录态。

> 切号会刷新该账号的令牌。如果 WorkBuddy 或 CodeBuddy 当前登录的正是这个账号，客户端可能需要重新登录。

### 导入本机账号

- **CodeBuddy**：点击「导入本机 CodeBuddy」，当前登录的账号会加入看板。
- **WorkBuddy**：新版 WorkBuddy 会加密保存登录信息，无法直接导入。请用「添加账号 → 官方一键登录」添加，之后仍可以从看板切换。

### 连接远端服务器

在「推送与调度 → 桌面端」选择「远端服务器」，填写服务器地址并登录，即可在桌面端管理服务器上的账号，同时照常切换本机客户端。

- 地址必须是 `https://`，只有 `127.0.0.1` 等本机地址可以用 `http://`。
- 服务器需要放行桌面端来源。仓库里的 `docker-compose.yml` 已默认设置 `CORS_ORIGINS=tauri://localhost,http://tauri.localhost,https://tauri.localhost`。
- 远端模式下，本机的定时签到会暂停，由服务器负责。

## Docker 部署

需要 Docker 和 Docker Compose。

```bash
git clone https://github.com/shenziggy0/workbuddy-hub.git
cd workbuddy-hub
docker compose up -d --build
```

打开 `http://服务器地址:8000`，第一个注册的账号就是管理员。

- 数据保存在项目目录下的 `./data`，包括 `workbuddy.db` 和加密密钥 `.secret_key`。**请一起备份**，丢失 `.secret_key` 后已保存的凭证无法解密。
- 生产环境建议在 `docker-compose.yml` 里设置固定的 `APP_SECRET_KEY`，并在前面加一层 HTTPS 反向代理（Caddy、Nginx 等）。
- 更新版本：先备份 `./data`，再运行 `git pull && docker compose up -d --build`。

## 本地开发

需要 Python 3.12 和 Node.js 22。

```bash
./scripts/dev.sh
```

脚本会创建 `.venv`、安装依赖，并启动后端（`http://127.0.0.1:8000`）和前端（`http://127.0.0.1:5173`）。开发数据保存在 `./data`。

## 从源码构建桌面端

macOS 需要 Node.js 22、Python 3.12、Rust（stable）和 Xcode 命令行工具：

```bash
./desktop/scripts/build.sh
```

脚本会依次打包后端、构建前端，再生成 `.app` 和 `.dmg`，产物在 `desktop/src-tauri/target/release/bundle/`。

Windows 需要 Node.js 22、Python 3.12、Rust（stable）和 Visual Studio Build Tools：

```powershell
./desktop/scripts/build.ps1
```

产物是 NSIS 安装包，同样位于 `desktop/src-tauri/target/release/bundle/`。

开发调试用 `./desktop/scripts/dev.sh`，它会直连本地的后端和前端开发服务器，不需要先打包。

## 配置项

通过环境变量配置，都有默认值：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DATA_DIR` | `./data` | 数据库和密钥所在目录 |
| `DB_PATH` | `$DATA_DIR/workbuddy.db` | 数据库文件路径 |
| `APP_SECRET_KEY` | 首次启动时自动生成 | 加密凭证用的密钥，设置后优先使用 |
| `JWT_EXPIRE_HOURS` | `168` | 登录有效期（小时） |
| `SCHEDULER_ENABLED` | `true` | 是否开启定时签到和旅行检查 |
| `SCHEDULER_POLL_SECONDS` | `30` | 定时任务的检查间隔（秒） |
| `TZ` | `Asia/Shanghai` | 签到时间所用的时区 |
| `CORS_ORIGINS` | 空 | 允许跨域访问的来源，逗号分隔；桌面端连接服务器时需要 `tauri://localhost,http://tauri.localhost,https://tauri.localhost` |
| `LOCAL_AUTO_LOGIN` | `false` | 桌面端本地模式的免登录开关，只接受来自本机的请求。服务器上请保持关闭 |

## 测试

```bash
cd backend && ../.venv/bin/python -m pytest
cd desktop/src-tauri && cargo test
```

## 项目结构

```
backend/    FastAPI 后端：接口、定时任务、WorkBuddy 协议、推送
frontend/   React + Vite 前端
desktop/    Tauri 桌面端：Rust 外壳、后端打包脚本、构建脚本
docs/       设计文档
scripts/    本地开发脚本
```

## 安全说明

- 服务器上 `LOCAL_AUTO_LOGIN` 默认为关闭，免登录接口只接受来自本机的请求。
- 桌面端切换账号时返回的登录凭证不会写入访问日志或任务日志。
- 桌面端只读写 WorkBuddy 和 CodeBuddy 的登录文件，不会改动它们的其他数据。
- 发现安全问题请通过 GitHub Issues 联系，不要在公开 Issue 里贴出真实凭证。
