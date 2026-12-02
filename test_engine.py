"""Тесты сетевой логики (без настоящего WebSocket): pytest test_engine.py

Вместо aiohttp-соединения используем FakeWS, поэтому тесты работают быстро и без сервера.
"""
import asyncio
import json

import pytest

from engine import Conn, GameError, Manager

VALID = [
    [[0, 0], [0, 1], [0, 2], [0, 3]], [[2, 0], [2, 1], [2, 2]], [[2, 4], [2, 5], [2, 6]],
    [[4, 0], [4, 1]], [[4, 3], [4, 4]], [[4, 6], [4, 7]],
    [[6, 0]], [[6, 2]], [[6, 4]], [[6, 6]],
]


class FakeWS:
    def __init__(self):
        self.closed = False
        self.sent: list[dict] = []

    async def send_json(self, msg):
        if self.closed:
            raise ConnectionResetError
        self.sent.append(msg)

    async def close(self):
        self.closed = True

    def of(self, kind):
        return [m for m in self.sent if m["type"] == kind]

    def last(self, kind):
        return self.of(kind)[-1]


class FakeDB:
    def __init__(self):
        self.games = []

    async def record_game(self, p1, p2, winner_id, duration, moves, reason, rated, room_id=""):
        self.games.append({
            "p1": p1,
            "p2": p2,
            "winner": winner_id,
            "reason": reason,
            "rated": rated,
            "moves": moves
        })
        return {p[0]: (1000, 1016 if p[0] == winner_id else 984) if rated else (1000, 1000) for p in (p1, p2)}


def client(uid, name=None):
    return Conn(uid, name or f"U{uid}", FakeWS())


async def say(mgr, conn, **msg):
    await mgr.on_message(conn, json.dumps(msg))


async def start_match(mgr):
    a, b = client(1, "Аня"), client(2, "Боря")
    await say(mgr, a, type="join")
    await say(mgr, b, type="join")
    await say(mgr, a, type="place", ships=VALID)
    await say(mgr, b, type="place", ships=VALID)
    return a, b, mgr.user_room[1]


async def play_to_end(mgr, conns, room):
    while room.state == "playing":
        p = room.players[room.turn]
        enemy = room.other(p)
        r, c = next(c for s in enemy.board.ships for c in sorted(s) if c not in enemy.board.hits)
        await say(mgr, conns[p.user_id], type="shot", r=r, c=c)


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- подбор и приглашения
def test_quick_search_pairs_two_players():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b = client(1), client(2)
        await say(mgr, a, type="join")
        assert a.ws.last("waiting")["private"] is False and len(mgr.queue) == 1
        await say(mgr, b, type="join")
        assert a.ws.last("placing")["opponent"] == "U2" and b.ws.last("placing")["opponent"] == "U1"
        assert mgr.queue == []

    run(scenario())


def test_cannot_play_with_yourself():
    async def scenario():
        mgr = Manager(FakeDB())
        a = client(1)
        await say(mgr, a, type="join")
        room = mgr.user_room[1]
        await say(mgr, client(1), type="join", resume=True)          # тот же user_id, другая вкладка
        await say(mgr, client(1), type="join", room=room.id)         # по собственной ссылке
        assert len(room.players) == 1 and room.state == "waiting"
        with pytest.raises(GameError, match="самим собой"):
            await mgr._join_by_invite(client(1), room.id)

    run(scenario())


def test_cancel_removes_from_queue():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b = client(1), client(2)
        await say(mgr, a, type="join")
        await say(mgr, a, type="leave")
        assert a.ws.of("left") and mgr.queue == [] and mgr.rooms == {}
        await say(mgr, b, type="join")
        assert b.ws.of("waiting") and not b.ws.of("placing")      # к ушедшему не подключили

    run(scenario())


def test_waiting_player_disconnect_leaves_queue():
    async def scenario():
        mgr = Manager(FakeDB())
        a = client(1)
        await say(mgr, a, type="join")
        a.ws.closed = True
        await mgr.on_disconnect(a)
        assert mgr.queue == [] and mgr.rooms == {} and mgr.user_room == {}

    run(scenario())


def test_invite_flow_full_and_missing_room():
    async def scenario():
        mgr = Manager(FakeDB(), invite_link=lambda rid: f"https://t.me/bot/app?startapp=room_{rid}")
        a, b, c, d = client(1), client(2), client(3), client(4)
        await say(mgr, a, type="join", private=True)
        w = a.ws.last("waiting")
        assert w["private"] and w["invite_url"].endswith(f"room_{w['room']}") and mgr.queue == []
        await say(mgr, b, type="join", room=w["room"])
        assert a.ws.of("placing") and b.ws.of("placing")
        await say(mgr, c, type="join", room=w["room"])               # комната уже заполнена
        assert c.ws.last("error")["code"] == "room_unavailable" and not c.ws.closed
        await say(mgr, d, type="join", room="нет-такой")
        assert d.ws.last("error")["code"] == "room_unavailable"

    run(scenario())


def test_invite_expires_after_ttl():
    async def scenario():
        mgr = Manager(FakeDB(), room_ttl=0.02)
        a, b = client(1), client(2)
        await say(mgr, a, type="join", private=True)
        room_id = a.ws.last("waiting")["room"]
        await asyncio.sleep(0.05)
        await say(mgr, b, type="join", room=room_id)
        err = b.ws.last("error")
        assert err["code"] == "room_unavailable" and "устарело" in err["message"]
        assert room_id not in mgr.rooms and a.ws.of("room_expired")

    run(scenario())


# ---------------------------------------------------------------- валидация и автомат состояний
def test_messages_in_wrong_state_are_rejected_without_closing():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b = client(1), client(2)
        await say(mgr, a, type="join")
        await say(mgr, b, type="join")
        await say(mgr, a, type="shot", r=0, c=0)                     # shot в состоянии placing
        assert a.ws.last("error") and not a.ws.closed
        await say(mgr, a, type="place", ships="мусор")
        await say(mgr, a, type="place", ships=VALID[:-1])
        assert len(a.ws.of("error")) == 3
        await say(mgr, a, type="place", ships=VALID)
        await say(mgr, a, type="place", ships=VALID)                 # повторная расстановка
        assert len(a.ws.of("error")) == 4 and not a.ws.closed

    run(scenario())


def test_bad_json_unknown_type_and_stranger():
    async def scenario():
        mgr = Manager(FakeDB())
        a, stranger = client(1), client(99)
        await mgr.on_message(a, "{не json")
        await say(mgr, a, type="hack")
        await say(mgr, stranger, type="shot", r=1, c=1)              # игрок вне партии
        assert len(a.ws.of("error")) == 2
        assert stranger.ws.last("error")["message"] == "Вы не в партии"

    run(scenario())


def test_shot_validation_in_game():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b, room = await start_match(mgr)
        conns = {1: a, 2: b}
        me = room.players[room.turn]
        other = room.other(me)
        await say(mgr, conns[other.user_id], type="shot", r=9, c=9)   # не свой ход
        assert conns[other.user_id].ws.last("error")["message"] == "Сейчас не ваш ход"
        await say(mgr, conns[me.user_id], type="shot", r="1", c=1.5)  # неверные типы
        await say(mgr, conns[me.user_id], type="shot", r=10, c=0)     # за полем
        assert len(conns[me.user_id].ws.of("error")) == 2
        await say(mgr, conns[me.user_id], type="shot", r=9, c=9)      # промах → ход соперника
        await say(mgr, conns[other.user_id], type="shot", r=9, c=9)
        await say(mgr, conns[me.user_id], type="shot", r=9, c=9)      # повторный выстрел в ту же клетку
        assert me.board is not None and not conns[me.user_id].ws.closed

    run(scenario())


# ---------------------------------------------------------------- полная партия и «читерство»
def test_full_game_and_opponent_ships_hidden_until_end():
    async def scenario():
        db = FakeDB()
        mgr = Manager(db)
        a, b, room = await start_match(mgr)
        await play_to_end(mgr, {1: a, 2: b}, room)
        assert room.state == "finished"
        for ws in (a.ws, b.ws):
            over = ws.last("game_over")
            assert len(over["opponent_ships"]) == 10 and over["reason"] == "win"
            # до конца партии расстановка соперника ни в одном сообщении не передавалась
            assert all("opponent_ships" not in m for m in ws.sent if m["type"] != "game_over")
        assert a.ws.last("game_over")["win"] != b.ws.last("game_over")["win"]
        assert db.games[0]["rated"] is True and db.games[0]["reason"] == "win"
        assert "rating" in a.ws.last("game_over")

    run(scenario())


def test_hit_keeps_turn_and_sunk_sends_halo():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b, room = await start_match(mgr)
        conns = {1: a, 2: b}
        shooter = room.players[room.turn]
        ws = conns[shooter.user_id].ws
        await say(mgr, conns[shooter.user_id], type="shot", r=6, c=0)     # однопалубный
        m = ws.last("shot")
        assert m["result"] == "sunk" and m["your_turn"] is True and len(m["halo"]) == 5
        assert m["left_opp"] == 9 and m["left_me"] == 10

    run(scenario())


# ---------------------------------------------------------------- таймер хода
def test_turn_timeout_makes_random_shot_then_technical_loss_after_3_skips():
    async def scenario():
        db = FakeDB()
        mgr = Manager(db, turn_seconds=0.04)
        a, _, room = await start_match(mgr)
        await asyncio.sleep(0.07)
        assert any(m["auto"] for m in a.ws.of("shot"))                    # выстрел за игрока
        for _ in range(60):
            if room.state == "finished":
                break
            await asyncio.sleep(0.05)
        assert room.state == "finished" and db.games[0]["reason"] == "timeout"
        await mgr.shutdown()

    run(scenario())


def test_manual_shot_resets_skip_counter():
    async def scenario():
        mgr = Manager(FakeDB(), turn_seconds=0.05)
        a, b, room = await start_match(mgr)
        p = room.players[room.turn]
        p.skips = 2
        await say(mgr, {1: a, 2: b}[p.user_id], type="shot", r=9, c=9)
        assert p.skips == 0
        await mgr.shutdown()

    run(scenario())


# ---------------------------------------------------------------- переподключение
def test_reconnect_restores_full_state_without_leaking_enemy_ships():
    async def scenario():
        mgr = Manager(FakeDB(), reconnect_seconds=5)
        a, b, room = await start_match(mgr)
        conns = {1: a, 2: b}
        shooter = room.players[room.turn]
        await say(mgr, conns[shooter.user_id], type="shot", r=0, c=0)     # попадание по полю соперника
        await say(mgr, conns[shooter.user_id], type="shot", r=9, c=9)     # промах

        a.ws.closed = True
        await mgr.on_disconnect(a)
        status = b.ws.last("opponent_status")
        assert status == {"type": "opponent_status", "connected": False, "left": 5}

        a2 = client(1, "Аня")
        await say(mgr, a2, type="join", resume=True)
        st = a2.ws.last("state")
        assert st["state"] == "playing" and st["turn_left"] > 0 and len(st["ships"]) == 10
        me = room.player_by_uid(1)
        foe = room.other(me)
        shown = {(r, c) for r, c, _ in st["enemy_board"]}
        assert shown == foe.board.shots                                    # только то, куда стреляли
        assert not any(cell in shown for s in foe.board.ships for cell in s if cell not in foe.board.hits)
        assert st["your_turn"] is (room.players[room.turn] is me)
        assert b.ws.last("opponent_status")["connected"] is True
        assert me.grace_task is None

    run(scenario())


def test_new_tab_replaces_old_connection():
    async def scenario():
        mgr = Manager(FakeDB())
        a, _, room = await start_match(mgr)
        a2 = client(1)
        await say(mgr, a2, type="join")                                    # без resume — всё равно вернём в партию
        assert a.ws.closed and a2.ws.last("state")["state"] == "playing"
        await mgr.on_disconnect(a)                                         # «хвост» старой вкладки ничего не ломает
        assert room.player_by_uid(1).ws is a2.ws

    run(scenario())


def test_technical_loss_if_player_does_not_return_in_time():
    async def scenario():
        db = FakeDB()
        mgr = Manager(db, reconnect_seconds=0.05)
        a, b, room = await start_match(mgr)
        a.ws.closed = True
        await mgr.on_disconnect(a)
        await asyncio.sleep(0.15)
        over = b.ws.last("game_over")
        assert over["win"] is True and over["reason"] == "disconnect" and room.state == "finished"
        assert db.games[0]["winner"] == 2 and db.games[0]["reason"] == "disconnect"

    run(scenario())


def test_return_in_time_cancels_technical_loss():
    async def scenario():
        mgr = Manager(FakeDB(), reconnect_seconds=0.1)
        a, _, room = await start_match(mgr)
        a.ws.closed = True
        await mgr.on_disconnect(a)
        await asyncio.sleep(0.03)
        await say(mgr, client(1), type="join", resume=True)
        await asyncio.sleep(0.15)
        assert room.state == "playing"

    run(scenario())


def test_resume_without_game_says_no_game():
    async def scenario():
        mgr = Manager(FakeDB())
        a = client(1)
        await say(mgr, a, type="join", resume=True)
        assert a.ws.of("no_game")

    run(scenario())


# ---------------------------------------------------------------- «ваш ход» в личку
def test_notifier_called_when_turn_passes_to_disconnected_player():
    async def scenario():
        calls = []

        async def notifier(uid, room_id):
            calls.append(uid)

        mgr = Manager(FakeDB(), notifier=notifier, reconnect_seconds=5)
        a, b, room = await start_match(mgr)
        room.turn = room.players.index(room.player_by_uid(2))              # ходит Боря
        a.ws.closed = True
        await mgr.on_disconnect(a)
        await say(mgr, b, type="shot", r=9, c=9)                           # промах → ход Ани (она свернула игру)
        await asyncio.sleep(0.02)
        assert calls == [1]
        await mgr.shutdown()

    run(scenario())


# ---------------------------------------------------------------- реванш, выход
def test_rematch_requires_both_players():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b, room = await start_match(mgr)
        conns = {1: a, 2: b}
        await play_to_end(mgr, conns, room)
        await say(mgr, a, type="rematch")
        assert a.ws.of("rematch_waiting") and b.ws.of("rematch_offer") and room.state == "finished"
        await say(mgr, b, type="rematch")
        assert room.state == "placing" and len(a.ws.of("placing")) == 2 and len(b.ws.of("placing")) == 2
        assert all(p.board is None for p in room.players)

    run(scenario())


def test_rematch_rejected_if_opponent_left():
    async def scenario():
        mgr = Manager(FakeDB())
        a, b, room = await start_match(mgr)
        await play_to_end(mgr, {1: a, 2: b}, room)
        await say(mgr, b, type="leave")
        assert a.ws.of("opponent_left")
        await say(mgr, a, type="rematch")
        assert "вышел" in a.ws.last("error")["message"]

    run(scenario())


def test_leaving_during_game_is_a_loss():
    async def scenario():
        db = FakeDB()
        mgr = Manager(db)
        a, b, _ = await start_match(mgr)
        await say(mgr, a, type="leave")
        assert b.ws.last("game_over")["win"] is True and b.ws.last("game_over")["reason"] == "leave"
        assert not a.ws.of("game_over") and db.games[0]["winner"] == 2

    run(scenario())


def test_friend_game_is_not_rated():
    async def scenario():
        db = FakeDB()
        mgr = Manager(db)
        a, b = client(1), client(2)
        await say(mgr, a, type="join", private=True)
        await say(mgr, b, type="join", room=a.ws.last("waiting")["room"])
        await say(mgr, a, type="place", ships=VALID)
        await say(mgr, b, type="place", ships=VALID)
        room = mgr.user_room[1]
        await play_to_end(mgr, {1: a, 2: b}, room)
        assert db.games[0]["rated"] is False and "rating" not in a.ws.last("game_over")

    run(scenario())


# ---------------------------------------------------------------- игра с компьютером
def test_computer_opponent_shoots_back():
    async def scenario():
        db = FakeDB()
        mgr = Manager(db, bot_delay=0.01)
        a = client(1)
        await say(mgr, a, type="join", bot=True)
        placing = a.ws.last("placing")
        assert placing["vs_bot"] is True and placing["rated"] is False
        await say(mgr, a, type="place", ships=VALID)
        room = mgr.user_room[1]
        human, bot = room.players
        assert bot.board is not None
        for _ in range(300):
            if any(m["by"] == "opponent" for m in a.ws.of("shot")) or room.state != "playing":
                break
            if room.players[room.turn] is human:
                r, c = bot.board.free_cells()[0]
                await say(mgr, a, type="shot", r=r, c=c)
            else:
                await asyncio.sleep(0.02)
        assert any(m["by"] == "opponent" for m in a.ws.of("shot"))
        assert db.games == []                                              # с компьютером рейтинг не считаем
        await mgr.shutdown()

    run(scenario())
