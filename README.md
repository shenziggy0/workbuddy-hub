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

## 运行核心测试

```bash
cd backend && ../.venv/bin/python -m pytest -v tests/test_core.py
```
