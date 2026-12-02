
"""История партий, статистика и рейтинг Эло (SQLite из стандартной библиотеки).

Синхронные функции выполняются в потоке (asyncio.to_thread),
чтобы не блокировать сервер.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import closing

START_RATING = 1000
K_FACTOR = 32


def expected_score(ra: float, rb: float) -> float:
    return 1 / (1 + 10 ** ((rb - ra) / 400))


def elo_update(
    ra: int,
    rb: int,
    score_a: float,
    k: int = K_FACTOR,
) -> tuple[int, int]:
    """score_a: 1 — победил A, 0 — победил B. Возвращает новые рейтинги (A, B)."""
    ea = expected_score(ra, rb)
    new_a = round(ra + k * (score_a - ea))
    new_b = round(rb + k * ((1 - score_a) - (1 - ea)))
    return new_a, new_b


SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    user_id     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    rating      INTEGER NOT NULL DEFAULT 1000,
    games       INTEGER NOT NULL DEFAULT 0,
    wins        INTEGER NOT NULL DEFAULT 0,
    rated_games INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS games (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id     TEXT,
    p1_id       INTEGER NOT NULL,
    p2_id       INTEGER NOT NULL,
    winner_id   INTEGER NOT NULL,
    duration    INTEGER NOT NULL,
    moves       INTEGER NOT NULL,
    reason      TEXT NOT NULL,       -- win | timeout | leave | disconnect
    rated       INTEGER NOT NULL,
    finished_at INTEGER NOT NULL
);
"""

_UPSERT = (
    "INSERT INTO players(user_id, name) VALUES(?, ?) "
    "ON CONFLICT(user_id) DO UPDATE SET name = excluded.name"
)


class Database:
    def __init__(self, path: str = "battleship.sqlite3"):
        self.path = path
        with closing(self._connect()) as conn, conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ---------------- синхронная часть ----------------

    def upsert_player_sync(self, user_id: int, name: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(_UPSERT, (user_id, name))

    def record_game_sync(
        self,
        p1: tuple[int, str],
        p2: tuple[int, str],
        winner_id: int,
        duration: int,
        moves: int,
        reason: str,
        rated: bool,
        room_id: str = "",
    ) -> dict[int, tuple[int, int]]:
        """Сохранить партию и (если rated) пересчитать Эло.

        Возвращает {user_id: (рейтинг_до, рейтинг_после)}.
        """
        with closing(self._connect()) as conn, conn:
            for uid, name in (p1, p2):
                conn.execute(_UPSERT, (uid, name))

            ratings = (
                conn.execute(
                    "SELECT rating FROM players WHERE user_id = ?",
                    (uid,),
                ).fetchone()["rating"]
                for uid, _ in (p1, p2)
            )
            r1, r2 = ratings

            if rated:
                n1, n2 = elo_update(
                    r1,
                    r2,
                    1.0 if winner_id == p1[0] else 0.0,
                )
            else:
                n1, n2 = r1, r2

            for (uid, _), new_rating in ((p1, n1), (p2, n2)):
                conn.execute(
                    "UPDATE players SET rating = ?, games = games + 1, "
                    "wins = wins + ?, rated_games = rated_games + ? "
                    "WHERE user_id = ?",
                    (
                        new_rating,
                        1 if uid == winner_id else 0,
                        1 if rated else 0,
                        uid,
                    ),
                )

            conn.execute(
                "INSERT INTO games("
                "room_id, p1_id, p2_id, winner_id, duration, "
                "moves, reason, rated, finished_at"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    room_id,
                    p1[0],
                    p2[0],
                    winner_id,
                    duration,
                    moves,
                    reason,
                    int(rated),
                    int(time.time()),
                ),
            )

            return {
                p1[0]: (r1, n1),
                p2[0]: (r2, n2),
            }

    def stats_sync(self, user_id: int) -> dict | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM players WHERE user_id = ?",
                (user_id,),
            ).fetchone()

            if row is None:
                return None

            rank = conn.execute(
                "SELECT COUNT(*) AS n FROM players "
                "WHERE rated_games > 0 AND rating > ?",
                (row["rating"],),
            ).fetchone()["n"] + 1

            games, wins = row["games"], row["wins"]

            return {
                "name": row["name"],
                "rating": row["rating"],
                "games": games,
                "wins": wins,
                "percent": round(100 * wins / games) if games else 0,
                "rank": rank if row["rated_games"] else None,
            }

    def leaderboard_sync(self, limit: int = 20) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT name, rating, games, wins FROM players "
                "WHERE rated_games > 0 "
                "ORDER BY rating DESC, wins DESC, user_id LIMIT ?",
                (limit,),
            ).fetchall()

            return [
                {"rank": i + 1, **dict(row)}
                for i, row in enumerate(rows)
            ]

    def history_sync(self, user_id: int, limit: int = 10) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM games "
                "WHERE p1_id = ? OR p2_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (user_id, user_id, limit),
            ).fetchall()

            return [dict(row) for row in rows]

    # ---------------- асинхронные обёртки ----------------

    async def upsert_player(self, user_id: int, name: str) -> None:
        await asyncio.to_thread(self.upsert_player_sync, user_id, name)

    async def record_game(self, *args, **kwargs):
        return await asyncio.to_thread(
            self.record_game_sync,
            *args,
            **kwargs,
        )

    async def stats(self, user_id: int):
        return await asyncio.to_thread(self.stats_sync, user_id)

    async def leaderboard(self, limit: int = 20):
        return await asyncio.to_thread(self.leaderboard_sync, limit)

    async def history(self, user_id: int, limit: int = 10):
        return await asyncio.to_thread(self.history_sync, user_id, limit)
