from __future__ import annotations

import hashlib
import hmac
import json
from urllib.parse import quote, unquote, urlencode

import pytest
import pytest_asyncio
from aiohttp import WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from config import Settings
from game import random_fleet
from server import create_app

TEST_TOKEN = "123456:TEST_ONLY_TOKEN"


def make_init_data(user_id: int = 9001, first_name: str = "API Tester", token: str = TEST_TOKEN) -> str:
    """Generate Telegram Web App initData signed with the documented HMAC scheme."""
    fields = {
        "auth_date": "1764650000",
        "query_id": "AAEAAAE",
        "user": json.dumps({"id": user_id, "first_name": first_name}, separators=(",", ":")),
    }
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return quote(urlencode(fields), safe="")


@pytest_asyncio.fixture
async def api_client(tmp_path):
    settings = Settings(
        bot_token=TEST_TOKEN,
        webapp_url="https://example.test",
        bot_username="battleship_test_bot",
        app_name="game",
        dev_mode=False,
        no_bot=True,
        db_path=str(tmp_path / "api.sqlite3"),
        host="127.0.0.1",
        port=0,
    )
    client = TestClient(TestServer(create_app(settings)))
    await client.start_server()
    try:
        yield client
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_leaderboard_returns_json_list(api_client):
    response = await api_client.get("/api/leaderboard")
    assert response.status == 200
    assert await response.json() == []


@pytest.mark.asyncio
async def test_me_without_init_data_is_unauthorized(api_client):
    response = await api_client.get("/api/me")
    assert response.status == 401


@pytest.mark.asyncio
async def test_me_with_forged_signature_is_unauthorized(api_client):
    forged = quote(unquote(make_init_data()).replace("hash=", "hash=deadbeef"), safe="")
    response = await api_client.get(f"/api/me?initData={forged}")
    assert response.status == 401


@pytest.mark.asyncio
async def test_me_with_valid_init_data_returns_identity(api_client):
    response = await api_client.get(f"/api/me?initData={make_init_data()}")
    assert response.status == 200
    payload = await response.json()
    assert payload["id"] == 9001
    assert payload["name"] == "API Tester"
    assert payload["stats"] is None
    assert payload["history"] == []


@pytest.mark.asyncio
async def test_me_rejects_invalid_user_payload(api_client):
    bad = make_init_data(user_id=-5)
    response = await api_client.get(f"/api/me?initData={bad}")
    assert response.status == 401


@pytest.mark.asyncio
async def test_two_authenticated_websocket_clients_enter_same_room(api_client):
    first = await api_client.ws_connect(f"/ws?initData={make_init_data(1001, 'Первый')}")
    second = await api_client.ws_connect(f"/ws?initData={make_init_data(1002, 'Второй')}")
    try:
        await first.send_json({"type": "join"})
        first_waiting = await first.receive_json(timeout=2)
        assert first_waiting["type"] == "waiting"

        await second.send_json({"type": "join"})
        first_placing = await first.receive_json(timeout=2)
        second_placing = await second.receive_json(timeout=2)
        assert first_placing["type"] == "placing"
        assert second_placing["type"] == "placing"
        assert first_placing["room"] == second_placing["room"] == first_waiting["room"]

        await first.send_json({"type": "place", "ships": random_fleet()})
        assert (await first.receive_json(timeout=2))["type"] == "placed"
        assert (await second.receive_json(timeout=2))["type"] == "opponent_placed"
        await second.send_json({"type": "place", "ships": random_fleet()})
        assert (await second.receive_json(timeout=2))["type"] == "placed"
        assert (await first.receive_json(timeout=2))["type"] == "start"
        assert (await second.receive_json(timeout=2))["type"] == "start"
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_websocket_rejects_forged_init_data(api_client):
    forged = quote(unquote(make_init_data()).replace("hash=", "hash=bad"), safe="")
    with pytest.raises(WSServerHandshakeError):
        await api_client.ws_connect(f"/ws?initData={forged}")
