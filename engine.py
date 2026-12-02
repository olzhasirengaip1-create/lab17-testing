"""Игровой движок: комнаты, конечный автомат, таймеры, переподключение, рейтинг.

Не зависит от aiohttp: «соединение» — любой объект с `closed`, `send_json()` и `close()`.
Благодаря этому всю сетевую логику можно тестировать без сервера (см. test_engine.py).

Состояния комнаты:  waiting → placing → playing → finished  (→ placing при реванше)
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from game import Board, ComputerAI, halo_of, random_fleet, validate_fleet

log = logging.getLogger("battleship")

TURN_SECONDS = 30        # время на ход
RECONNECT_SECONDS = 60   # время на возвращение после обрыва
ROOM_TTL = 600           # приглашение живёт 10 минут
MAX_SKIPS = 3            # пропусков хода подряд до поражения
FINISHED_TTL = 1800      # сколько хранить завершённую комнату (для реванша / переподключения)


class GameError(ValueError):
    """Ошибка, которую нужно показать игроку (соединение при этом НЕ рвётся)."""

    def __init__(self, message: str, code: str = "bad_request"):
        super().__init__(message)
        self.code = code


@dataclass(eq=False)
class Conn:
    """Одно WebSocket-соединение авторизованного пользователя."""
    user_id: int
    name: str
    ws: Any


@dataclass(eq=False)
class Player:
    user_id: int
    name: str
    ws: Any = None
    board: Board | None = None
    is_bot: bool = False
    skips: int = 0
    rematch: bool = False
    left: bool = False
    grace_task: asyncio.Task | None = None
    grace_deadline: float = 0.0
    last_notified: float = 0.0

    @property
    def connected(self) -> bool:
        return self.is_bot or (self.ws is not None and not self.ws.closed)


@dataclass(eq=False)
class Room:
    id: str
    private: bool = False
    vs_bot: bool = False
    players: list[Player] = field(default_factory=list)
    state: str = "waiting"
    turn: int = 0
    turn_seq: int = 0
    turn_deadline: float = 0.0
    turn_task: asyncio.Task | None = None
    bot_task: asyncio.Task | None = None
    ai: ComputerAI = field(default_factory=ComputerAI)
    created: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    moves: int = 0
    results: dict[int, dict] = field(default_factory=dict)

    @property
    def rated(self) -> bool:
        """Рейтинг меняют только партии из быстрого поиска."""
        return not self.private and not self.vs_bot

    def other(self, p: Player) -> Player:
        return self.players[1] if self.players[0] is p else self.players[0]

    def opponent_of(self, p: Player) -> Player | None:
        return self.other(p) if len(self.players) == 2 else None

    def player_by_uid(self, uid: int) -> Player | None:
        return next((p for p in self.players if not p.is_bot and p.user_id == uid), None)


def _int(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise GameError("Координаты должны быть целыми числами")
    return v


def _cancel(task: asyncio.Task | None) -> None:
    if task is not None and task is not asyncio.current_task() and not task.done():
        task.cancel()


class Manager:
    def __init__(
        self,
        db: Any,
        notifier: Callable[[int, str], Awaitable[None]] | None = None,
        invite_link: Callable[[str], str | None] | None = None,
        *,
        turn_seconds: float = TURN_SECONDS,
        reconnect_seconds: float = RECONNECT_SECONDS,
        room_ttl: float = ROOM_TTL,
        bot_delay: float = 0.9,
    ):
        self.db = db
        self.notifier = notifier            # async (user_id, room_id): «ваш ход» в личку
        self.invite_link = invite_link      # room_id -> ссылка t.me/...?startapp=room_<id>
        self.turn_seconds = turn_seconds
        self.reconnect_seconds = reconnect_seconds
        self.room_ttl = room_ttl
        self.bot_delay = bot_delay
        self.rooms: dict[str, Room] = {}
        self.queue: list[Room] = []         # комнаты быстрого поиска
        self.user_room: dict[int, Room] = {}
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ утилиты
    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)

        def done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if not t.cancelled() and t.exception():
                log.error("Ошибка в фоновой задаче", exc_info=t.exception())

        task.add_done_callback(done)
        return task

    async def send(self, p: Player, msg: dict) -> None:
        ws = p.ws
        if p.is_bot or ws is None or ws.closed:
            return
        try:
            await ws.send_json(msg)
        except (ConnectionError, RuntimeError, OSError):
            pass  # соединение умирает — обработает on_disconnect

    async def _error(self, conn: Conn, message: str, code: str = "bad_request") -> None:
        try:
            await conn.ws.send_json({"type": "error", "message": message, "code": code})
        except (ConnectionError, RuntimeError, OSError):
            pass

    def _invite(self, room: Room) -> str | None:
        return self.invite_link(room.id) if (room.private and self.invite_link) else None

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # ------------------------------------------------------------------ вход сообщений
    async def on_message(self, conn: Conn, text: str) -> None:
        """Единая точка входа. Любая ошибка клиента → сообщение error, соединение живёт."""
        try:
            try:
                msg = json.loads(text)
            except json.JSONDecodeError as exc:
                raise GameError("Некорректный JSON") from exc
            await self._dispatch(conn, msg)
        except GameError as e:
            await self._error(conn, str(e), e.code)
        except ValueError as e:                       # ошибки правил: «сюда уже стреляли», «неверный флот»…
            await self._error(conn, str(e))
        except (TypeError, KeyError, AttributeError):
            await self._error(conn, "Неверные поля сообщения")

    async def _dispatch(self, conn: Conn, msg: Any) -> None:
        if not isinstance(msg, dict):
            raise GameError("Ожидался JSON-объект")
        kind = msg.get("type")
        if kind == "join":
            return await self.join(conn, msg)
        room = self.user_room.get(conn.user_id)
        if room is None:
            raise GameError("Вы не в партии")
        p = room.player_by_uid(conn.user_id)
        if p is None or p.ws is not conn.ws:
            raise GameError("Это соединение не принадлежит игроку партии")   # «чужой» игрок / старая вкладка
        if kind == "place":
            await self.place(room, p, msg)
        elif kind == "shot":
            await self.shot(room, p, msg)
        elif kind == "rematch":
            await self.rematch(room, p)
        elif kind == "leave":
            await self.leave(room, p)
        else:
            raise GameError("Неизвестная команда")

    # ------------------------------------------------------------------ вход в игру
    async def join(self, conn: Conn, msg: dict) -> None:
        uid = conn.user_id
        wanted = msg.get("room")
        resume = bool(msg.get("resume"))
        existing = self.user_room.get(uid)

        if existing is not None:
            p = existing.player_by_uid(uid)
            if (existing.state in ("placing", "playing") or resume
                    or (existing.state == "waiting" and wanted == existing.id)):
                return await self._attach(conn, existing, p)        # переподключение
            await self._leave_quietly(existing, p)                   # игрок хочет другую игру
        elif resume:
            await conn.ws.send_json({"type": "no_game"})
            return

        if wanted is not None:
            await self._join_by_invite(conn, wanted)
        elif msg.get("bot"):
            await self._create_bot_game(conn)
        elif msg.get("private"):
            room = self._new_room(conn, private=True)
            await self._announce_waiting(room)
        else:
            await self._quick_search(conn)

    def _new_room(self, conn: Conn, *, private: bool = False, vs_bot: bool = False) -> Room:
        room = Room(id=secrets.token_urlsafe(6), private=private, vs_bot=vs_bot)
        room.players.append(Player(conn.user_id, conn.name, conn.ws))
        self.rooms[room.id] = room
        self.user_room[conn.user_id] = room
        return room

    async def _announce_waiting(self, room: Room) -> None:
        await self.send(room.players[0], {
            "type": "waiting", "room": room.id, "private": room.private,
            "invite_url": self._invite(room),
        })

    async def _quick_search(self, conn: Conn) -> None:
        while self.queue:
            room = self.queue.pop(0)
            if room.id not in self.rooms or room.state != "waiting" or len(room.players) != 1:
                continue
            if room.players[0].user_id == conn.user_id:
                raise GameError("Нельзя играть с самим собой")
            return await self._add_second(room, conn)
        room = self._new_room(conn)
        self.queue.append(room)
        await self._announce_waiting(room)

    async def _join_by_invite(self, conn: Conn, room_id: Any) -> None:
        room = self.rooms.get(room_id) if isinstance(room_id, str) else None
        if room is None:
            raise GameError("Комната не найдена или приглашение устарело", "room_unavailable")
        if room.state == "waiting" and time.time() - room.created > self.room_ttl:
            await self._expire(room)
            raise GameError("Приглашение устарело (старше 10 минут)", "room_unavailable")
        if room.state != "waiting" or len(room.players) >= 2:
            raise GameError("Эта комната уже заполнена", "room_unavailable")
        if room.players[0].user_id == conn.user_id:
            raise GameError("Нельзя играть с самим собой")
        await self._add_second(room, conn)

    async def _add_second(self, room: Room, conn: Conn) -> None:
        if room in self.queue:
            self.queue.remove(room)
        room.players.append(Player(conn.user_id, conn.name, conn.ws))
        self.user_room[conn.user_id] = room
        await self._start_placing(room)

    async def _create_bot_game(self, conn: Conn) -> None:
        room = self._new_room(conn, vs_bot=True)
        room.players.append(Player(-1, "Компьютер 🤖", is_bot=True))
        await self._start_placing(room)

    async def _start_placing(self, room: Room) -> None:
        room.state = "placing"
        room.moves = 0
        room.results.clear()
        room.ai = ComputerAI()
        for p in room.players:
            p.board = Board(validate_fleet(random_fleet())) if p.is_bot else None
            p.skips = 0
            p.rematch = False
        for p in room.players:
            await self.send(p, {
                "type": "placing", "room": room.id, "opponent": room.other(p).name,
                "rated": room.rated, "vs_bot": room.vs_bot,
            })

    # ------------------------------------------------------------------ расстановка
    async def place(self, room: Room, p: Player, msg: dict) -> None:
        if room.state != "placing" or p.board is not None:
            raise GameError("Сейчас нельзя расставлять корабли")
        ships = msg.get("ships")
        if not isinstance(ships, list) or len(ships) > 10 or any(
                not isinstance(s, list) or len(s) > 4 for s in ships):
            raise GameError("Неверный состав флота")
        p.board = Board(validate_fleet(ships))
        await self.send(p, {"type": "placed"})
        o = room.opponent_of(p)
        if o is not None and o.board is None:
            await self.send(o, {"type": "opponent_placed"})
        if all(x.board for x in room.players):
            await self._start_game(room)

    async def _start_game(self, room: Room) -> None:
        room.state = "playing"
        room.turn = random.randrange(2)
        room.started_at = time.time()
        room.moves = 0
        self._begin_turn(room)
        for i, p in enumerate(room.players):
            await self.send(p, {
                "type": "start", "your_turn": i == room.turn,
                "turn_seconds": self.turn_seconds, "turn_left": self.turn_seconds,
            })

    # ------------------------------------------------------------------ ходы и таймер
    def _begin_turn(self, room: Room) -> None:
        """Запустить отсчёт хода для room.players[room.turn] (старый таймер отменяется)."""
        _cancel(room.turn_task)
        _cancel(room.bot_task)
        room.turn_seq += 1
        room.turn_deadline = time.time() + self.turn_seconds
        cur = room.players[room.turn]
        if cur.is_bot:
            room.bot_task = self._spawn(self._bot_move(room, room.turn_seq))
        else:
            room.turn_task = self._spawn(self._turn_timer(room, room.turn_seq))
            if not cur.connected:
                self._maybe_notify(room, cur)

    async def _turn_timer(self, room: Room, seq: int) -> None:
        await asyncio.sleep(self.turn_seconds)
        if room.state == "playing" and room.turn_seq == seq:
            await self._on_turn_timeout(room)

    async def _on_turn_timeout(self, room: Room) -> None:
        cur = room.players[room.turn]
        enemy = room.other(cur)
        cur.skips += 1
        if cur.skips >= MAX_SKIPS:
            await self.finish(room, enemy, "timeout")
            return
        cell = random.choice(enemy.board.free_cells())      # выстрел за игрока в случайную свободную клетку
        await self._shoot(room, cur, cell, auto=True)

    async def _bot_move(self, room: Room, seq: int) -> None:
        await asyncio.sleep(self.bot_delay)
        if room.state != "playing" or room.turn_seq != seq:
            return
        bot = room.players[room.turn]
        human = room.other(bot)
        await self._shoot(room, bot, room.ai.choose(human.board), auto=False)

    async def shot(self, room: Room, p: Player, msg: dict) -> None:
        if room.state != "playing":
            raise GameError("Игра не идёт")
        if room.players[room.turn] is not p:
            raise GameError("Сейчас не ваш ход")
        await self._shoot(room, p, (_int(msg.get("r")), _int(msg.get("c"))), auto=False)

    async def _shoot(self, room: Room, shooter: Player, cell: tuple[int, int], auto: bool) -> None:
        enemy = room.other(shooter)
        result, sunk = enemy.board.shoot(cell)      # бросит ValueError при повторе / выходе за поле
        room.moves += 1
        if not auto:
            shooter.skips = 0
        if result == "miss":
            room.turn = 1 - room.turn               # при попадании ход остаётся
        halo = sorted(halo_of(sunk)) if sunk else []
        payload = {
            "type": "shot", "r": cell[0], "c": cell[1], "result": result,
            "sunk": [list(x) for x in sunk], "halo": [list(x) for x in halo], "auto": auto,
            "turn_seconds": self.turn_seconds,
        }
        won = enemy.board.all_sunk()
        if not won:
            self._begin_turn(room)
        for p, by, foe in ((shooter, "me", enemy), (enemy, "opponent", shooter)):
            await self.send(p, {
                **payload, "by": by, "your_turn": (not won) and room.players[room.turn] is p,
                "turn_left": self.turn_seconds, "left_me": p.board.ships_left(),
                "left_opp": foe.board.ships_left(),
            })
        if won:
            await self.finish(room, shooter, "win")

    # ------------------------------------------------------------------ конец партии
    async def finish(self, room: Room, winner: Player, reason: str) -> None:
        if room.state == "finished":
            return
        room.state = "finished"
        room.finished_at = time.time()
        _cancel(room.turn_task)
        _cancel(room.bot_task)
        for p in room.players:
            _cancel(p.grace_task)
        duration = int(room.finished_at - room.started_at) if room.started_at else 0

        ratings = None
        if not room.vs_bot:
            a, b = room.players
            try:
                ratings = await self.db.record_game(
                    (a.user_id, a.name), (b.user_id, b.name), winner.user_id,
                    duration, room.moves, reason, room.rated, room.id)
            except Exception:
                log.exception("Не удалось сохранить партию")

        for p in room.players:
            if p.is_bot:
                continue
            o = room.other(p)
            payload: dict = {
                "type": "game_over", "win": p is winner, "reason": reason,
                "duration": duration, "moves": room.moves, "rated": room.rated,
                # Только теперь расстановка соперника уходит на клиент
                "opponent_ships": [[list(c) for c in sorted(s)] for s in o.board.ships] if o.board else [],
            }
            if ratings and room.rated and p.user_id in ratings:
                old, new = ratings[p.user_id]
                payload["rating"] = {"value": new, "delta": new - old}
            room.results[p.user_id] = payload
            if not p.left:
                await self.send(p, payload)

    async def rematch(self, room: Room, p: Player) -> None:
        if room.state != "finished":
            raise GameError("Реванш доступен только после окончания партии")
        o = room.other(p)
        if o.left:
            raise GameError("Соперник уже вышел из комнаты")
        p.rematch = True
        if o.is_bot or o.rematch:
            await self._start_placing(room)
        else:
            await self.send(p, {"type": "rematch_waiting"})
            await self.send(o, {"type": "rematch_offer"})

    async def leave(self, room: Room, p: Player) -> None:
        """Выход: из очереди/ожидания, из завершённой партии или сдача во время игры."""
        o = room.opponent_of(p)
        if room.state in ("placing", "playing"):
            p.left = True
            self.user_room.pop(p.user_id, None)
            await self.send(p, {"type": "left"})
            if room.vs_bot:
                self._destroy(room)
            else:
                await self.finish(room, o, "leave")
            return
        await self._leave_quietly(room, p)
        await self.send(p, {"type": "left"})

    async def _leave_quietly(self, room: Room, p: Player) -> None:
        p.left = True
        self.user_room.pop(p.user_id, None)
        o = room.opponent_of(p)
        if room.state == "finished" and o is not None and not o.left:
            await self.send(o, {"type": "opponent_left"})
        if room.state == "waiting" or o is None or o.left or room.vs_bot:
            self._destroy(room)

    def _destroy(self, room: Room) -> None:
        _cancel(room.turn_task)
        _cancel(room.bot_task)
        for p in room.players:
            _cancel(p.grace_task)
            if self.user_room.get(p.user_id) is room and not p.is_bot:
                del self.user_room[p.user_id]
        self.rooms.pop(room.id, None)
        if room in self.queue:
            self.queue.remove(room)

    async def _expire(self, room: Room) -> None:
        for p in room.players:
            await self.send(p, {"type": "room_expired"})
        self._destroy(room)

    # ------------------------------------------------------------------ обрывы и возврат
    async def on_disconnect(self, conn: Conn) -> None:
        room = self.user_room.get(conn.user_id)
        if room is None:
            return
        p = room.player_by_uid(conn.user_id)
        if p is None or p.ws is not conn.ws:
            return                      # эта вкладка уже заменена новым соединением
        p.ws = None
        o = room.opponent_of(p)
        if room.state == "waiting":
            if not room.private:
                self._destroy(room)     # из очереди выпадаем сразу
            else:
                self._start_grace(room, p)
        elif room.state in ("placing", "playing"):
            self._start_grace(room, p)
            if o is not None:
                await self.send(o, {"type": "opponent_status", "connected": False,
                                    "left": self.reconnect_seconds})
            if room.state == "playing" and room.players[room.turn] is p:
                self._maybe_notify(room, p)

    def _start_grace(self, room: Room, p: Player) -> None:
        _cancel(p.grace_task)
        p.grace_deadline = time.time() + self.reconnect_seconds
        p.grace_task = self._spawn(self._grace(room, p))

    async def _grace(self, room: Room, p: Player) -> None:
        await asyncio.sleep(self.reconnect_seconds)
        if p.connected or room.id not in self.rooms:
            return
        if room.state == "waiting" or room.vs_bot:
            self._destroy(room)
        elif room.state in ("placing", "playing"):
            await self.finish(room, room.other(p), "disconnect")     # техническое поражение

    async def _attach(self, conn: Conn, room: Room, p: Player) -> None:
        old = p.ws
        p.ws, p.name = conn.ws, conn.name
        if old is not None and old is not conn.ws and not old.closed:
            try:
                await old.close()
            except (TimeoutError, ConnectionError, OSError) as exc:
                log.debug("Не удалось закрыть старое соединение: %s", exc)
        _cancel(p.grace_task)
        p.grace_task = None
        await self.send(p, self._snapshot(room, p))
        o = room.opponent_of(p)
        if o is not None and room.state in ("placing", "playing"):
            await self.send(o, {"type": "opponent_status", "connected": True})

    def _snapshot(self, room: Room, p: Player) -> dict:
        """Полное текущее состояние для вернувшегося игрока. Чужие корабли сюда НЕ попадают."""
        o = room.opponent_of(p)
        snap: dict = {
            "type": "state", "state": room.state, "room": room.id, "private": room.private,
            "vs_bot": room.vs_bot, "rated": room.rated, "invite_url": self._invite(room),
            "opponent": o.name if o else None,
            "opponent_connected": o.connected if o else None,
            "opponent_reconnect_left": (max(0, round(o.grace_deadline - time.time()))
                                        if o and not o.connected and o.grace_task else None),
        }
        if room.state == "placing":
            snap["placed"] = p.board is not None
            snap["opponent_placed"] = bool(o and o.board)
            if p.board:
                snap["ships"] = [[list(c) for c in sorted(s)] for s in p.board.ships]
        elif room.state == "playing":
            snap.update(
                ships=[[list(c) for c in sorted(s)] for s in p.board.ships],
                my_board=p.board.view(),            # куда стрелял соперник
                enemy_board=o.board.view(),         # куда стрелял я (только попадания/промахи)
                your_turn=room.players[room.turn] is p,
                turn_seconds=self.turn_seconds,
                turn_left=max(0.0, room.turn_deadline - time.time()),
                left_me=p.board.ships_left(), left_opp=o.board.ships_left(),
            )
        elif room.state == "finished":
            snap["result"] = room.results.get(p.user_id)
            snap["rematch_requested"] = p.rematch
            snap["opponent_wants_rematch"] = bool(o and o.rematch)
            snap["opponent_left"] = bool(o and o.left)
        return snap

    def _maybe_notify(self, room: Room, p: Player) -> None:
        """Игрок свернул Mini App, а ход перешёл к нему — бот пишет в личку."""
        now = time.time()
        if self.notifier is None or p.is_bot or p.connected or now - p.last_notified < 20:
            return
        p.last_notified = now
        self._spawn(self._safe_notify(p.user_id, room.id))

    async def _safe_notify(self, user_id: int, room_id: str) -> None:
        try:
            await self.notifier(user_id, room_id)
        except Exception:
            log.warning("Не удалось отправить уведомление пользователю %s", user_id, exc_info=True)

    # ------------------------------------------------------------------ уборка
    async def sweep(self) -> None:
        """Удалить просроченные приглашения и старые завершённые комнаты."""
        now = time.time()
        for room in list(self.rooms.values()):
            if room.state == "waiting" and now - room.created > self.room_ttl:
                await self._expire(room)
            elif room.state == "finished" and now - room.finished_at > FINISHED_TTL:
                self._destroy(room)

