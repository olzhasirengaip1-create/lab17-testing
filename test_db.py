"""Тесты рейтинга Эло и хранения истории: pytest test_db.py"""
from db import Database, elo_update


def test_elo_equal_ratings():
    assert elo_update(1000, 1000, 1.0) == (1016, 984)      # K = 32 → ±16


def test_elo_upset_gives_more_points():
    new_a, new_b = elo_update(800, 1200, 1.0)              # слабый обыграл сильного
    assert new_a - 800 > 16 and 1200 - new_b > 16


def test_elo_is_zero_sum_roughly():
    a, b = elo_update(1100, 950, 0.0)
    assert abs((a - 1100) + (b - 950)) <= 1


def test_rated_game_updates_rating_and_stats(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    res = db.record_game_sync((1, "Аня"), (2, "Боря"), 1, 120, 40, "win", True, "room1")
    assert res == {1: (1000, 1016), 2: (1000, 984)}
    s = db.stats_sync(1)
    assert (s["games"], s["wins"], s["percent"], s["rating"], s["rank"]) == (1, 1, 100, 1016, 1)
    assert db.stats_sync(2)["rating"] == 984


def test_friend_game_does_not_change_rating(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    db.record_game_sync((1, "Аня"), (2, "Боря"), 2, 60, 20, "leave", False, "room2")
    s = db.stats_sync(2)
    assert s["games"] == 1 and s["wins"] == 1 and s["rating"] == 1000
    assert db.leaderboard_sync() == []                     # в рейтинге только быстрые партии


def test_leaderboard_sorted_and_history(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    db.record_game_sync((1, "Аня"), (2, "Боря"), 1, 10, 5, "win", True)
    db.record_game_sync((3, "Вика"), (1, "Аня"), 3, 10, 5, "timeout", True)
    board = db.leaderboard_sync(20)
    assert [r["rank"] for r in board] == [1, 2, 3]
    assert board[0]["rating"] >= board[1]["rating"] >= board[2]["rating"]
    hist = db.history_sync(1)
    assert len(hist) == 2 and hist[0]["reason"] == "timeout"
