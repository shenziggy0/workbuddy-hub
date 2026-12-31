"""桌面端 Sidecar 入口：在随机回环端口运行现有 FastAPI 后端。

与 Tauri 壳的约定：
- 启动后向 stdout 输出一行 `WB_SIDECAR_PORT=<端口>`，壳据此得知监听地址；
- stdin 由壳持有。壳正常退出、崩溃或被强杀时管道都会关闭，此处读到 EOF 即自行退出，不留孤儿进程。
"""

from __future__ import annotations

import os
import socket
import sys
import threading

import uvicorn

GRACEFUL_SECONDS = 3


def _exit_when_parent_closes(server: uvicorn.Server) -> None:
    sys.stdin.buffer.read()
    server.should_exit = True
    # 优雅退出卡住时兜底强退
    fallback = threading.Timer(GRACEFUL_SECONDS + 2, os._exit, args=(0,))
    fallback.daemon = True
    fallback.start()


def main() -> None:
    # 配置依赖环境变量（DATA_DIR 等），由壳在启动前注入，因此延迟到此处导入
    from app.main import app

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))

    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=GRACEFUL_SECONDS)
    )
    threading.Thread(target=_exit_when_parent_closes, args=(server,), daemon=True).start()

    print(f"WB_SIDECAR_PORT={sock.getsockname()[1]}", flush=True)
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
