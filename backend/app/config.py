"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path


def _default_static_dir() -> Path:
    env_dir = os.getenv("STATIC_DIR")
    if env_dir:
        return Path(env_dir)
    docker_static = Path("/app/static")
    if docker_static.is_dir():
        return docker_static
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _default_hosting_db_path() -> Path:
    env_path = os.getenv("HOSTING_DB_PATH")
    if env_path:
        return Path(env_path)
    if Path("/app").is_dir():
        return Path("/app/data/hosting.db")
    return Path("data/hosting.db")


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the Wiseman auto-scoring service."""

    port: int = int(os.getenv("PORT", "8000"))
    session_ttl_seconds: int = int(os.getenv("SESSION_TTL_SECONDS", "1800"))
    session_cleanup_interval: int = int(os.getenv("SESSION_CLEANUP_INTERVAL", "60"))
    upstream_timeout: float = float(os.getenv("UPSTREAM_TIMEOUT", "30.0"))
    login_browser_timeout: float = float(os.getenv("LOGIN_BROWSER_TIMEOUT", "300.0"))
    login_browser_headless: bool = os.getenv("LOGIN_BROWSER_HEADLESS", "0").lower() in (
        "1",
        "true",
        "yes",
    )
    chromium_path: str | None = os.getenv("CHROMIUM_PATH") or None
    static_dir: Path = _default_static_dir()
    hosting_db_path: Path = _default_hosting_db_path()
    hosting_encryption_key: str | None = os.getenv("HOSTING_ENCRYPTION_KEY") or None
    hosting_scheduler_interval: float = float(os.getenv("HOSTING_SCHEDULER_INTERVAL", "30"))
    hosting_max_concurrency: int = int(os.getenv("HOSTING_MAX_CONCURRENCY", "1"))
    hosting_schedule: str = os.getenv("HOSTING_SCHEDULE", "0 0 * * 0")
    hosting_timezone: str = os.getenv("HOSTING_TIMEZONE", "Asia/Hong_Kong")


settings = Settings()
