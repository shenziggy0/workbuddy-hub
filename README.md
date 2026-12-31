# WorkBuddy 多账号签到与运维看板

私有部署的轻量多用户 Web 系统，用于集中托管多个 WorkBuddy 账号的每日自动签到、派猫猫旅行闭环与多渠道消息推送。

## 核心特性

- **轻量多用户与隐私隔离**：首个注册账号自动成为超级管理员，后续仅限管理员手动开号或邀请码注册；凭据使用 Fernet 加密存储，各用户仅管理自己名下的账号。
- **双通道账号接入**：支持 Refresh Token（自动轮换续期）与网页会话（`WBAUTH1:` 授权码 / `Copy as cURL`，回放原始 `User-Agent`）。
- **智能分频调度**：按用户设定时间带随机抖动批量签到；按旅行 `arrive_at` 时间点自动完成「先领积分 -> 未达上限再派出」闭环。
- **个人消息推送**：支持飞书、钉钉、企业微信、Telegram、Bark、通用 Webhook 六种渠道的汇总播报与凭据失效单次告警。

## 快速启动

### 方式一：本地开发

```bash
chmod +x scripts/dev.sh
./scripts/dev.sh
```

访问 `http://127.0.0.1:5173`（Vite 代理 `/api` 至 `127.0.0.1:8000`）。

### 方式二：Docker 单容器部署

```bash
docker compose up -d --build
```

访问 `http://localhost:8000`，数据持久化在 `./data` 目录（含 `workbuddy.db` 与 `.secret_key`）。

### 方式三：macOS 桌面端

内置后端，免登录即用；关闭窗口后常驻菜单栏，继续定时签到。数据保存在 `~/Library/Application Support/workbuddy-auto/`。

```bash
./desktop/scripts/build.sh   # 需要 Node 22、Python 3.12、Rust
```

产物在 `desktop/src-tauri/target/release/bundle/`（`.app` 与 `.dmg`，仅 Apple Silicon）。安装包未经公证，复制到其他 Mac 后首次打开需在「系统设置 → 隐私与安全性」中放行。

- **本机切号**：把看板里的 RT 账号切换为本机 WorkBuddy 或 CodeBuddy 的登录账号，切换前自动备份，可一键恢复。网页会话账号没有 Refresh Token，不支持切换。
- **导入本机账号**：CodeBuddy 可直接导入。新版 WorkBuddy 会加密登录态，无法导入，请用「添加账号」登录。
- **连接远端服务器**：在「推送与调度 → 桌面端」填写服务器地址（需 HTTPS），并在服务器上设置 `CORS_ORIGINS=tauri://localhost`。

开发调试运行 `./desktop/scripts/dev.sh`，直连本地 uvicorn 与 Vite，无需先打包。

## 运行测试

```bash
cd backend && ../.venv/bin/python -m pytest
cd desktop/src-tauri && cargo test
```
