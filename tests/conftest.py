from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import Chat, Message

from db import Database


class MockedSession(BaseSession):
    """Локальная сессия aiogram: записывает Telegram API-вызовы, сеть не использует."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.fail_with: Exception | None = None

    async def close(self) -> None:
        return None

    async def make_request(
        self, bot: Bot, method: TelegramMethod[TelegramType], timeout: int | None = None
    ) -> TelegramType:
        self.requests.append(method)
        if self.fail_with is not None:
            raise self.fail_with
        if method.__api_method__ == "sendMessage":
            chat_id = int(method.chat_id)
            return Message(
                message_id=len(self.requests),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id, type="private"),
                text=method.text,
            )
        return method.__returning__()  # type: ignore[call-arg,return-value]

    async def stream_content(self, url: str, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        if False:
            yield b""

    def last(self, method_name: str):
        return next((m for m in reversed(self.requests) if m.__api_method__ == method_name), None)


@pytest.fixture
async def db(tmp_path):
    return Database(str(tmp_path / "test.sqlite3"))


@pytest.fixture
def mocked_session() -> MockedSession:
    return MockedSession()


@pytest.fixture
async def bot(mocked_session: MockedSession) -> AsyncGenerator[Bot, None]:
    instance = Bot("123456:TEST_TOKEN_FOR_UNIT_TESTS", session=mocked_session)
    yield instance
    await instance.session.close()
