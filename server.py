
"""Сервер «Морского боя»: aiohttp (WebSocket + статика + API) и бот aiogram в одном процессе.

Запуск: python server.py
Настройки — в .env, см. .env.example.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from urllib.parse import parse_qsl

from aiohttp import WSMsgType, web

from config import BASE_DIR, Settings, load_settings
from db import Database
from engine import Conn, Manager

log = logging.getLogger("battleship")

SETTINGS = web.AppKey("settings", Settings)
MANAGER = web.AppKey("manager", Manager)
DB = web.AppKey("db", Database)

WEBAPP_DIR = BASE_DIR / "webapp"


def authenticate(request: web.Request, settings: Settings) -> tuple[int, str]:
    """Проверить подпись initData Telegram Mini App."""
    q = request.query

    if settings.dev_mode and q.get("dev_id"):
        # Вход без Telegram — только в DEV_MODE.
        try:
            uid = int(q["dev_id"])
        except ValueError as exc:
            raise web.HTTPBadRequest(text="dev_id must be int") from exc

        if uid <= 0:
            raise web.HTTPBadRequest(text="dev_id must be positive")

        return uid, (q.get("dev_name") or f"Игрок {uid}")[:32]

    # Telegram Mini App signature verification (HMAC-SHA256).
    # Используем стандартную библиотеку, чтобы тестировать авторизацию
    # без импорта aiogram.
    raw = q.get("initData", "")

    try:
        pairs = dict(
            parse_qsl(
                raw,
                keep_blank_values=True,
                strict_parsing=True,
            )
        )
        received_hash = pairs.pop("hash")

        if not settings.bot_token or not received_hash:
            raise ValueError("missing signature")

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(pairs.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            settings.bot_token.encode(),
            hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError("invalid signature")

        user_data = json.loads(pairs["user"])
        uid = int(user_data["id"])

        if uid <= 0:
            raise ValueError("invalid user id")

    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise web.HTTPUnauthorized(text="bad initData") from exc

    name = (
        user_data.get("first_name")
        or user_data.get("username")
        or f"Игрок {uid}"
    )

    return uid, str(name)[:32]


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    settings = request.app[SETTINGS]

    # Подпись проверяем ДО начала игры.
    user_id, name = authenticate(request, settings)

    # Ping/pong каждые 20 секунд.
    ws = web.WebSocketResponse(
        heartbeat=20,
        max_msg_size=64 * 1024,
    )

    await ws.prepare(request)

    conn = Conn(user_id, name, ws)
    manager = request.app[MANAGER]

    try:
        await request.app[DB].upsert_player(user_id, name)

        async for raw in ws:
            if raw.type == WSMsgType.TEXT:
                await manager.on_message(conn, raw.data)

    finally:
        await manager.on_disconnect(conn)

    return ws


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(
        WEBAPP_DIR / "index.html",
        headers={"Cache-Control": "no-store"},
    )


async def api_leaderboard(request: web.Request) -> web.Response:
    return web.json_response(
        await request.app[DB].leaderboard(20)
    )


async def api_me(request: web.Request) -> web.Response:
    user_id, name = authenticate(
        request,
        request.app[SETTINGS],
    )

    stats = await request.app[DB].stats(user_id)
    history = await request.app[DB].history(user_id, 10)

    return web.json_response({
        "id": user_id,
        "name": name,
        "stats": stats,
        "history": history,
    })


async def background(app: web.Application):
    """Фоновые задачи: уборка комнат и бот с long polling."""

    settings = app[SETTINGS]
    manager = app[MANAGER]

    tasks: list[asyncio.Task] = []

    async def sweeper() -> None:
        while True:
            await asyncio.sleep(30)
            await manager.sweep()

    tasks.append(asyncio.create_task(sweeper()))

    bot = None

    if settings.bot_token and not settings.no_bot:
        from aiogram import Bot

        from bot import build_dispatcher, notify_your_turn

        bot = Bot(settings.bot_token)
        dp = build_dispatcher(
            app[DB],
            settings.webapp_url,
        )

        async def notifier(user_id: int, room_id: str) -> None:
            await notify_your_turn(
                bot,
                settings.webapp_url,
                user_id,
            )

        manager.notifier = notifier

        tasks.append(
            asyncio.create_task(
                dp.start_polling(
                    bot,
                    handle_signals=False,
                )
            )
        )

        log.info("Бот запущен (long polling)")

    else:
        log.warning(
            "Бот не запущен (нет BOT_TOKEN или NO_BOT=1): "
            "/start, /stats и уведомления недоступны"
        )

    yield

    for task in tasks:
        task.cancel()

    await asyncio.gather(
        *tasks,
        return_exceptions=True,
    )

    await manager.shutdown()

    if bot:
        await bot.session.close()


def create_app(settings: Settings | None = None) -> web.Application:
    settings = settings or load_settings()
    db = Database(settings.db_path)

    def invite_link(room_id: str) -> str | None:
        if not settings.bot_username:
            return None

        base = f"https://t.me/{settings.bot_username}"

        if settings.app_name:
            base += f"/{settings.app_name}"

        return f"{base}?startapp=room_{room_id}"

    app = web.Application()

    app[SETTINGS] = settings
    app[DB] = db
    app[MANAGER] = Manager(
        db,
        invite_link=invite_link,
    )

    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/api/leaderboard", api_leaderboard)
    app.router.add_get("/api/me", api_me)

    app.router.add_static(
        "/static/",
        path=WEBAPP_DIR,
        show_index=False,
    )

    app.cleanup_ctx.append(background)

    return app


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg = load_settings()

    if not cfg.bot_token and not cfg.dev_mode:
        raise SystemExit(
            "Задайте BOT_TOKEN в .env "
            "(или DEV_MODE=1 для проверки в браузере без Telegram)"
        )

    web.run_app(
        create_app(cfg),
        host=cfg.host,
        port=cfg.port,
    )
