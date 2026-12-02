
"""Настройки из переменных окружения / файла .env (без внешних зависимостей)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, _, value = line.partition("=")
        os.environ.setdefault(
            key.strip(),
            value.strip().strip('"').strip("'"),
        )


@dataclass(frozen=True)
class Settings:
    bot_token: str
    webapp_url: str
    bot_username: str
    app_name: str
    dev_mode: bool
    no_bot: bool
    db_path: str
    host: str
    port: int


def _get_flag(name: str) -> bool:
    """Преобразует значение переменной окружения в bool."""
    return os.getenv(name, "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def load_settings() -> Settings:
    _load_dotenv(BASE_DIR / ".env")

    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        webapp_url=os.getenv("WEBAPP_URL", "").strip().rstrip("/"),
        bot_username=os.getenv("BOT_USERNAME", "").strip().lstrip("@"),
        app_name=os.getenv("APP_NAME", "").strip(),
        dev_mode=_get_flag("DEV_MODE"),
        no_bot=_get_flag("NO_BOT"),
        db_path=os.getenv(
            "DB_PATH",
            str(BASE_DIR / "battleship.sqlite3"),
        ),
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8080")),
    )
