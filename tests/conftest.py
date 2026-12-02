"""Общие фикстуры: бот без сети, диспетчер и фабрики апдейтов."""
from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import Chat, Message, PreCheckoutQuery, SuccessfulPayment, Update, User

from app.shop import Product, Store, create_router


class MockedSession(BaseSession):
    """Сессия не обращается к Telegram, а записывает вызванные методы."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[TelegramType],
        timeout: int | None = None,  # noqa: ASYNC109
    ):
        self.requests.append(method)
        returning = method.__returning__
        if returning is Message:
            chat_id = getattr(method, "chat_id", 1)
            return Message(
                message_id=len(self.requests),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id, type="private"),
                text=getattr(method, "text", None),
            )
        return True

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs) -> AsyncGenerator[bytes, None]:
        yield b""

    def last(self, method_type: type[TelegramMethod]) -> TelegramMethod:
        found = [request for request in self.requests if isinstance(request, method_type)]
        assert found, f"Бот не вызывал {method_type.__name__}"
        return found[-1]


@pytest.fixture
def session() -> MockedSession:
    return MockedSession()


@pytest.fixture
def bot(session: MockedSession) -> Bot:
    return Bot(token="42:TEST", session=session)


@pytest.fixture
def store() -> Store:
    return Store(products={
        "py": Product(id="py", title="Python с нуля", price=50),
        "old": Product(id="old", title="Снятый курс", price=10, active=False),
    })


@pytest.fixture
def dp(store: Store) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher["store"] = store
    dispatcher.include_router(create_router())
    return dispatcher


USER = User(id=1001, is_bot=False, first_name="Тест")
_update_id = 0


def _next_id() -> int:
    global _update_id
    _update_id += 1
    return _update_id


def message_update(text: str | None = None, user: User = USER, **kwargs: Any) -> Update:
    return Update(
        update_id=_next_id(),
        message=Message(
            message_id=_next_id(),
            date=datetime.now(UTC),
            chat=Chat(id=user.id, type="private"),
            from_user=user,
            text=text,
            **kwargs,
        ),
    )


def pre_checkout_update(payload: str, amount: int, user: User = USER) -> Update:
    return Update(
        update_id=_next_id(),
        pre_checkout_query=PreCheckoutQuery(
            id=str(_next_id()),
            from_user=user,
            currency="XTR",
            total_amount=amount,
            invoice_payload=payload,
        ),
    )


def payment_update(
    payload: str,
    charge_id: str,
    amount: int = 50,
    user: User = USER,
) -> Update:
    return message_update(
        user=user,
        successful_payment=SuccessfulPayment(
            currency="XTR",
            total_amount=amount,
            invoice_payload=payload,
            telegram_payment_charge_id=charge_id,
            provider_payment_charge_id="",
        ),
    )
