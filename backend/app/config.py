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


settings = Settings()
