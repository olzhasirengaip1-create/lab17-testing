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
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    bot_token: str
    webapp_url: str       # публичный https-адрес сервера (ngrok / cloudflared / домен)
    bot_username: str     # без @
    app_name: str         # short name Mini App из BotFather (/newapp); можно пустым
    dev_mode: bool        # вход без Telegram: /?dev_id=1&dev_name=Аня
    no_bot: bool          # не запускать polling бота (удобно для локальной отладки)
    db_path: str
    host: str
    port: int


def load_settings() -> Settings:
    _load_dotenv(BASE_DIR / ".env")
    flag = lambda name: os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")
    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        webapp_url=os.getenv("WEBAPP_URL", "").strip().rstrip("/"),
        bot_username=os.getenv("BOT_USERNAME", "").strip().lstrip("@"),
        app_name=os.getenv("APP_NAME", "").strip(),
        dev_mode=flag("DEV_MODE"),
        no_bot=flag("NO_BOT"),
        db_path=os.getenv("DB_PATH", str(BASE_DIR / "battleship.sqlite3")),
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8080")),
    )
