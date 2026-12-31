from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, get_settings
from .db import init_db
from .routers import accounts, admin, auth, settings as settings_router
from .scheduler import scheduler_loop


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    cfg = custom_settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = cfg
        init_db(cfg.db_path)
        task: asyncio.Task | None = None
        if cfg.scheduler_enabled:
            task = asyncio.create_task(scheduler_loop(cfg))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(title="WorkBuddy Multi-Account Dashboard", lifespan=lifespan)
    app.state.settings = cfg

    if cfg.cors_origins:
        # 鉴权只走 Authorization 头，不使用 Cookie，因此无需 allow_credentials
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.cors_origins),
            allow_methods=["*"],
            allow_headers=["*"],
        )

    app.include_router(auth.router)
    app.include_router(accounts.router)
    app.include_router(settings_router.router)
    app.include_router(admin.router)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    dist_dir = cfg.frontend_dist_dir
    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and dist_dir in candidate.parents:
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
