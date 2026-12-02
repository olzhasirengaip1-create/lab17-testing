
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from aiogram.types import Chat, Message, Update, User

from bot import build_dispatcher, notify_your_turn
from db import Database

USER_ID = 501


def make_update(text: str, update_id: int = 1) -> Update:
    user = User(
        id=USER_ID,
        is_bot=False,
        first_name="Тестовый игрок",
    )
    message = Message(
        message_id=update_id,
        date=datetime.now(UTC),
        chat=Chat(id=USER_ID, type="private"),
        from_user=user,
        text=text,
    )
    return Update(update_id=update_id, message=message)


@pytest.mark.asyncio
async def test_start_sends_webapp_button(bot, mocked_session, db):
    dp = build_dispatcher(
        db,
        "[https://example.test/app](https://example.test/app)",
    )
    await dp.feed_update(bot, make_update("/start"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "Морской бой" in sent.text
    assert (
        sent.reply_markup.inline_keyboard[0][0].web_app.url
        == "[https://example.test/app](https://example.test/app)"
    )


@pytest.mark.asyncio
async def test_start_without_url_returns_configuration_hint(
    bot,
    mocked_session,
    db,
):
    dp = build_dispatcher(db, "")
    await dp.feed_update(bot, make_update("/start"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "WEBAPP_URL не задан" in sent.text


@pytest.mark.asyncio
async def test_stats_without_games_shows_empty_state(
    bot,
    mocked_session,
    db,
):
    dp = build_dispatcher(
        db,
        "[https://example.test](https://example.test)",
    )
    await dp.feed_update(bot, make_update("/stats"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "ещё не сыграли" in sent.text


@pytest.mark.asyncio
async def test_stats_after_recorded_game_shows_rating(
    bot,
    mocked_session,
    db,
):
    await db.record_game(
        (USER_ID, "Тестовый игрок"),
        (502, "Соперник"),
        USER_ID,
        120,
        35,
        "win",
        True,
        "room-1",
    )
    dp = build_dispatcher(
        db,
        "[https://example.test](https://example.test)",
    )
    await dp.feed_update(bot, make_update("/stats"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "Партий: 1" in sent.text
    assert "Побед: 1" in sent.text
    assert "Рейтинг Эло:" in sent.text


@pytest.mark.asyncio
async def test_start_with_deep_link_payload_still_opens_app(
    bot,
    mocked_session,
    db,
):
    dp = build_dispatcher(
        db,
        "[https://example.test](https://example.test)",
    )
    await dp.feed_update(bot, make_update("/start room_abcd"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "Морской бой" in sent.text


@pytest.mark.asyncio
async def test_unrelated_text_does_not_send_message(
    bot,
    mocked_session,
    db,
):
    dp = build_dispatcher(
        db,
        "[https://example.test](https://example.test)",
    )
    await dp.feed_update(bot, make_update("привет"))

    assert mocked_session.requests == []


@pytest.mark.asyncio
async def test_stats_for_unrated_player_omits_leaderboard_rank(
    bot,
    mocked_session,
    db,
):
    await db.record_game(
        (USER_ID, "Тестовый игрок"),
        (502, "Соперник"),
        USER_ID,
        90,
        20,
        "win",
        False,
        "friend-room",
    )
    dp = build_dispatcher(
        db,
        "[https://example.test](https://example.test)",
    )
    await dp.feed_update(bot, make_update("/stats"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "Рейтинг Эло:" in sent.text
    assert "Место в рейтинге" not in sent.text


@pytest.mark.asyncio
async def test_start_is_independent_between_dispatchers(
    bot,
    mocked_session,
    db,
):
    first = build_dispatcher(
        db,
        "[https://first.example](https://first.example)",
    )
    second = build_dispatcher(
        db,
        "[https://second.example](https://second.example)",
    )

    await first.feed_update(bot, make_update("/start", 1))
    await second.feed_update(bot, make_update("/start", 2))

    assert len(
        [
            m
            for m in mocked_session.requests
            if m.__api_method__ == "sendMessage"
        ]
    ) == 2

    assert (
        mocked_session.requests[-1]
        .reply_markup.inline_keyboard[0][0]
        .web_app.url
        == "[https://second.example](https://second.example)"
    )


@pytest.mark.asyncio
async def test_notify_your_turn_sends_return_button(
    bot,
    mocked_session,
):
    await notify_your_turn(
        bot,
        "[https://example.test/game](https://example.test/game)",
        USER_ID,
    )

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "Ваш ход" in sent.text
    assert (
        sent.reply_markup.inline_keyboard[0][0].web_app.url
        == "[https://example.test/game](https://example.test/game)"
    )


@pytest.mark.asyncio
async def test_stats_uses_user_id_from_update(
    bot,
    mocked_session,
    tmp_path,
):
    database = Database(str(tmp_path / "isolated.sqlite3"))
    await database.upsert_player(777, "Другой")

    dp = build_dispatcher(
        database,
        "[https://example.test](https://example.test)",
    )
    await dp.feed_update(bot, make_update("/stats"))

    sent = mocked_session.last("sendMessage")
    assert sent is not None
    assert "ещё не сыграли" in sent.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("Telegram timeout"),
        ConnectionError("Telegram unavailable"),
        RuntimeError("429 Too Many Requests"),
        RuntimeError("500 Telegram server error"),
    ],
    ids=["timeout", "connection", "rate-limit", "server-error"],
)
async def test_telegram_service_failures_are_observable(
    bot,
    mocked_session,
    failure,
):
    """External Telegram transport is replaced by MockedSession; no network is used."""
    mocked_session.fail_with = failure

    with pytest.raises(type(failure)):
        await notify_your_turn(
            bot,
            "[https://example.test](https://example.test)",
            USER_ID,
        )
