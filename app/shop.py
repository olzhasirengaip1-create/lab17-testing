"""Мини-магазин из ЛР №8 — объект тестирования."""
from __future__ import annotations

from dataclasses import dataclass, field

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import LabeledPrice, Message, PreCheckoutQuery


@dataclass
class Product:
    id: str
    title: str
    price: int
    active: bool = True


@dataclass
class Store:
    """Хранилище в памяти. В реальном проекте — репозиторий поверх БД."""
    products: dict[str, Product] = field(default_factory=dict)
    purchases: dict[str, tuple[int, str]] = field(default_factory=dict)

    def has_purchase(self, user_id: int, product_id: str) -> bool:
        return (user_id, product_id) in self.purchases.values()

    def add_purchase(self, charge_id: str, user_id: int, product_id: str) -> bool:
        """Идемпотентно сохраняет платёж: один charge_id учитывается только раз."""
        if charge_id in self.purchases:
            return False
        self.purchases[charge_id] = (user_id, product_id)
        return True


def parse_payload(payload: str) -> str | None:
    kind, _, product_id = payload.partition(":")
    return product_id if kind == "product" and product_id else None


async def buy(message: Message, command: CommandObject, store: Store) -> None:
    product = store.products.get((command.args or "").strip())
    if product is None or not product.active:
        await message.answer("Товар не найден или недоступен. Использование: /buy <id>")
        return
    await message.answer_invoice(
        title=product.title,
        description=product.title,
        payload=f"product:{product.id}",
        currency="XTR",
        prices=[LabeledPrice(label=product.title, amount=product.price)],
        provider_token="",
    )


async def pre_checkout(query: PreCheckoutQuery, store: Store) -> None:
    product_id = parse_payload(query.invoice_payload)
    product = store.products.get(product_id or "")
    if product is None or not product.active:
        await query.answer(ok=False, error_message="Товар недоступен")
    elif store.has_purchase(query.from_user.id, product.id):
        await query.answer(ok=False, error_message="Вы уже купили этот товар")
    elif query.total_amount != product.price:
        await query.answer(ok=False, error_message="Цена изменилась, откройте счёт заново")
    else:
        await query.answer(ok=True)


async def on_paid(message: Message, store: Store) -> None:
    """Выдаёт доступ один раз; лишний/неизвестный платёж возвращает."""
    payment = message.successful_payment
    product_id = parse_payload(payment.invoice_payload)

    # Повторная доставка одного и того же update не должна вызывать второй возврат.
    if payment.telegram_payment_charge_id in store.purchases:
        return

    product = store.products.get(product_id or "")
    if product is None or not product.active or store.has_purchase(message.from_user.id, product.id):
        await message.bot.refund_star_payment(
            user_id=message.from_user.id,
            telegram_payment_charge_id=payment.telegram_payment_charge_id,
        )
        return

    created = store.add_purchase(
        payment.telegram_payment_charge_id,
        message.from_user.id,
        product.id,
    )
    if created:
        await message.answer("Спасибо за покупку! Доступ открыт.")


def create_router() -> Router:
    """Каждый вызов создаёт новый Router для отдельного Dispatcher."""
    router = Router()
    router.message.register(buy, Command("buy"))
    router.pre_checkout_query.register(pre_checkout)
    router.message.register(on_paid, F.successful_payment)
    return router
