
from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import (
    Chat,
    Message,
    PreCheckoutQuery,
    SuccessfulPayment,
    Update,
    User,
)

from app.shop import Product, Store, create_router
from db import Database


class MockedSession(BaseSession):
    """Тестовая сессия без обращения к Telegram API."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.fail_with: Exception | None = None

    async def close(self) -> None:
        return None

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[TelegramType],
        timeout: int | None = None,  # noqa: ASYNC109
    ) -> TelegramType:
        self.requests.append(method)

        if self.fail_with is not None:
            raise self.fail_with

        # Telegram возвращает Message для отправки сообщений и счетов.
        if method.__api_method__ in ("sendMessage", "sendInvoice"):
            chat_id = int(method.chat_id)

            return Message(
                message_id=len(self.requests),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id, type="private"),
                text=getattr(method, "text", None),
            )

        # Эти методы Telegram возвращают bool.
        if method.__api_method__ in (
            "answerPreCheckoutQuery",
            "refundStarPayment",
        ):
            return True

        return method.__returning__()  # type: ignore[call-arg,return-value]

    async def stream_content(
        self,
        url: str,
        headers=None,
        timeout=30,  # noqa: ASYNC109
        chunk_size=65536,
        raise_for_status=True,
    ):
        if False:
            yield b""

    def last(self, method_type):
        """Возвращает последний запрос указанного типа или названия."""
        return next(
            (
                method
                for method in reversed(self.requests)
                if (
                    method.__api_method__ == method_type
                    if isinstance(method_type, str)
                    else isinstance(method, method_type)
                )
            ),
            None,
        )


@pytest.fixture
async def db(tmp_path):
    return Database(str(tmp_path / "test.sqlite3"))


@pytest.fixture
def mocked_session() -> MockedSession:
    return MockedSession()


@pytest.fixture
async def bot(
    mocked_session: MockedSession,
) -> AsyncGenerator[Bot, None]:
    instance = Bot(
        "123456:TEST_TOKEN_FOR_UNIT_TESTS",
        session=mocked_session,
    )

    yield instance

    await instance.session.close()


@pytest.fixture
def session(mocked_session: MockedSession) -> MockedSession:
    return mocked_session


@pytest.fixture
def store() -> Store:
    instance = Store()

    instance.products["py"] = Product(
        id="py",
        title="Python",
        price=50,
    )

    instance.products["old"] = Product(
        id="old",
        title="Old course",
        price=10,
        active=False,
    )

    return instance


@pytest.fixture
def dp(store: Store) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher["store"] = store
    dispatcher.include_router(create_router())

    return dispatcher


def test_user() -> User:
    return User(
        id=1001,
        is_bot=False,
        first_name="Test",
    )


def message_update(text: str) -> Update:
    return Update(
        update_id=1,
        message=Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=1001, type="private"),
            from_user=test_user(),
            text=text,
        ),
    )


def pre_checkout_update(
    payload: str,
    amount: int,
) -> Update:
    return Update(
        update_id=2,
        pre_checkout_query=PreCheckoutQuery(
            id="pre_checkout_1",
            from_user=test_user(),
            currency="XTR",
            total_amount=amount,
            invoice_payload=payload,
        ),
    )


def payment_update(
    payload: str,
    charge_id: str,
    amount: int = 50,
) -> Update:
    return Update(
        update_id=3,
        message=Message(
            message_id=3,
            date=datetime.now(UTC),
            chat=Chat(id=1001, type="private"),
            from_user=test_user(),
            successful_payment=SuccessfulPayment(
                currency="XTR",
                total_amount=amount,
                invoice_payload=payload,
                telegram_payment_charge_id=charge_id,
                provider_payment_charge_id="",
            ),
        ),
    )
