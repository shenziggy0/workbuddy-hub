from __future__ import annotations

import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    secret_key: str
    jwt_expire_hours: int
    scheduler_enabled: bool
    scheduler_poll_seconds: int
    frontend_dist_dir: Path
    tz: str
    # 桌面端 Sidecar 专用：允许本机回环地址免登，Web/Docker 部署必须保持关闭
    local_auto_login: bool = False
    # 允许跨域访问的来源；默认空表示不开启 CORS
    cors_origins: tuple[str, ...] = ()


def _load_or_create_secret_key(data_dir: Path) -> str:
    env_key = os.environ.get("APP_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    key_file = data_dir / ".secret_key"
    if key_file.is_file():
        val = key_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    data_dir.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_urlsafe(48)
    key_file.write_text(generated, encoding="utf-8")
    try:
        os.chmod(key_file, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return generated


def get_settings() -> Settings:
    base_dir = Path(__file__).resolve().parent.parent.parent
    data_dir = Path(os.environ.get("DATA_DIR", str(base_dir / "data"))).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path(os.environ.get("DB_PATH", str(data_dir / "workbuddy.db"))).resolve()
    secret_key = _load_or_create_secret_key(data_dir)
    jwt_expire_hours = int(os.environ.get("JWT_EXPIRE_HOURS", "168"))
    scheduler_enabled = os.environ.get("SCHEDULER_ENABLED", "true").lower() not in ("0", "false", "no")
    scheduler_poll_seconds = int(os.environ.get("SCHEDULER_POLL_SECONDS", "30"))
    frontend_dist_dir = Path(
        os.environ.get("FRONTEND_DIST_DIR", str(base_dir / "frontend" / "dist"))
    ).resolve()
    tz = os.environ.get("TZ", "Asia/Shanghai")
    local_auto_login = os.environ.get("LOCAL_AUTO_LOGIN", "false").strip().lower() in ("1", "true", "yes")
    cors_origins = tuple(o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip())
    return Settings(
        data_dir=data_dir,
        db_path=db_path,
        secret_key=secret_key,
        jwt_expire_hours=jwt_expire_hours,
        scheduler_enabled=scheduler_enabled,
        scheduler_poll_seconds=scheduler_poll_seconds,
        frontend_dist_dir=frontend_dist_dir,
        tz=tz,
        local_auto_login=local_auto_login,
        cors_origins=cors_origins,
    )
