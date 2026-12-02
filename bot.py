"""Бот-лаунчер: /start (кнопка Mini App), /stats (статистика) и уведомление «ваш ход»."""
from __future__ import annotations

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from db import Database


def _open_keyboard(webapp_url: str, text: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=text, web_app=WebAppInfo(url=webapp_url)),
    ]])


def build_dispatcher(db: Database, webapp_url: str) -> Dispatcher:
    router = Router()

    @router.message(CommandStart())
    async def start(message: Message) -> None:
        if not webapp_url:
            await message.answer("WEBAPP_URL не задан — укажите публичный https-адрес сервера в .env")
            return
        await message.answer(
            "⚓ <b>Морской бой</b>\n\nИграйте с случайным соперником или позовите друга по ссылке.",
            reply_markup=_open_keyboard(webapp_url, "⚓ Играть"),
            parse_mode="HTML",
        )

    @router.message(Command("stats"))
    async def stats(message: Message) -> None:
        s = await db.stats(message.from_user.id)
        if not s or not s["games"]:
            await message.answer("Вы ещё не сыграли ни одной партии. Нажмите /start и вперёд!")
            return
        rank = f"\nМесто в рейтинге: {s['rank']}" if s["rank"] else ""
        await message.answer(
            f"📊 <b>Ваша статистика</b>\n"
            f"Партий: {s['games']}\nПобед: {s['wins']} ({s['percent']}%)\n"
            f"Рейтинг Эло: {s['rating']}{rank}",
            parse_mode="HTML",
        )

    dp = Dispatcher()
    dp.include_router(router)
    return dp


async def notify_your_turn(bot: Bot, webapp_url: str, user_id: int) -> None:
    """Личное сообщение «ваш ход» с кнопкой возврата в игру."""
    await bot.send_message(
        user_id,
        "🎯 <b>Ваш ход!</b> Соперник ждёт выстрела.",
        reply_markup=_open_keyboard(webapp_url, "Вернуться в игру"),
        parse_mode="HTML",
    )
