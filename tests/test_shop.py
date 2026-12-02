"""Unit- и интеграционные тесты магазина."""
import pytest
from aiogram.methods import AnswerPreCheckoutQuery, RefundStarPayment, SendInvoice, SendMessage

from app.shop import Store, parse_payload
from tests.conftest import message_update, payment_update, pre_checkout_update


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ("product:py", "py"),
        ("product:", None),
        ("sub:premium", None),
        ("", None),
        ("product:python-101", "python-101"),
        ("Product:py", None),
        (":py", None),
        ("product:two:parts", "two:parts"),
        ("subscription:gold", None),
        ("product:0", "0"),
    ],
)
def test_parse_payload(payload, expected):
    assert parse_payload(payload) == expected


def test_add_purchase_is_idempotent():
    store = Store()
    assert store.add_purchase("ch_1", 1, "py") is True
    assert store.add_purchase("ch_1", 1, "py") is False
    assert len(store.purchases) == 1


def test_has_purchase_true_and_false():
    store = Store()
    store.add_purchase("ch_1", 1, "py")
    assert store.has_purchase(1, "py") is True
    assert store.has_purchase(2, "py") is False
    assert store.has_purchase(1, "other") is False


def test_store_keeps_different_charge_ids():
    store = Store()
    assert store.add_purchase("ch_1", 1, "py") is True
    assert store.add_purchase("ch_2", 2, "py") is True
    assert len(store.purchases) == 2


async def test_buy_sends_invoice(bot, dp, session):
    await dp.feed_update(bot, message_update("/buy py"))
    invoice = session.last(SendInvoice)
    assert invoice.currency == "XTR"
    assert invoice.payload == "product:py"
    assert invoice.prices[0].amount == 50


async def test_buy_unknown_product(bot, dp, session):
    await dp.feed_update(bot, message_update("/buy nope"))
    assert "не найден" in session.last(SendMessage).text


async def test_buy_without_argument(bot, dp, session):
    await dp.feed_update(bot, message_update("/buy"))
    assert "Использование" in session.last(SendMessage).text


async def test_buy_inactive_product(bot, dp, session):
    await dp.feed_update(bot, message_update("/buy old"))
    assert "недоступен" in session.last(SendMessage).text
    assert not any(isinstance(item, SendInvoice) for item in session.requests)


async def test_pre_checkout_ok(bot, dp, session):
    await dp.feed_update(bot, pre_checkout_update("product:py", 50))
    assert session.last(AnswerPreCheckoutQuery).ok is True


async def test_pre_checkout_rejects_wrong_price(bot, dp, session):
    await dp.feed_update(bot, pre_checkout_update("product:py", 1))
    assert session.last(AnswerPreCheckoutQuery).ok is False


async def test_pre_checkout_rejects_inactive_product(bot, dp, session):
    await dp.feed_update(bot, pre_checkout_update("product:old", 10))
    answer = session.last(AnswerPreCheckoutQuery)
    assert answer.ok is False
    assert answer.error_message == "Товар недоступен"


async def test_pre_checkout_rejects_unknown_payload(bot, dp, session):
    await dp.feed_update(bot, pre_checkout_update("unknown:py", 50))
    assert session.last(AnswerPreCheckoutQuery).ok is False


async def test_pre_checkout_rejects_repeat_purchase(bot, dp, session, store):
    store.add_purchase("previous", 1001, "py")
    await dp.feed_update(bot, pre_checkout_update("product:py", 50))
    answer = session.last(AnswerPreCheckoutQuery)
    assert answer.ok is False
    assert "уже купили" in answer.error_message


async def test_successful_payment_opens_access(bot, dp, session, store):
    await dp.feed_update(bot, payment_update("product:py", "ch_1"))
    assert store.has_purchase(1001, "py")
    assert "Доступ открыт" in session.last(SendMessage).text


async def test_duplicate_update_does_not_grant_access_twice(bot, dp, session, store):
    await dp.feed_update(bot, payment_update("product:py", "ch_42"))
    await dp.feed_update(bot, payment_update("product:py", "ch_42"))
    assert len(store.purchases) == 1
    thanks = [item for item in session.requests if isinstance(item, SendMessage)]
    assert len(thanks) == 1
    assert not any(isinstance(item, RefundStarPayment) for item in session.requests)


async def test_second_payment_for_same_course_is_refunded(bot, dp, session, store):
    await dp.feed_update(bot, payment_update("product:py", "ch_first"))
    await dp.feed_update(bot, payment_update("product:py", "ch_second"))
    refunds = [item for item in session.requests if isinstance(item, RefundStarPayment)]
    assert len(refunds) == 1
    assert refunds[0].user_id == 1001
    assert refunds[0].telegram_payment_charge_id == "ch_second"
    assert len(store.purchases) == 1


async def test_unknown_payload_payment_is_refunded(bot, dp, session):
    await dp.feed_update(bot, payment_update("unknown:product", "ch_unknown"))
    assert any(isinstance(item, RefundStarPayment) for item in session.requests)
    assert not any(isinstance(item, SendMessage) for item in session.requests)


async def test_payment_for_inactive_product_is_refunded(bot, dp, session):
    await dp.feed_update(bot, payment_update("product:old", "ch_old", amount=10))
    assert any(isinstance(item, RefundStarPayment) for item in session.requests)
