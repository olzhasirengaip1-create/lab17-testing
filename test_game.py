"""Тесты логики игры: pytest test_game.py"""
import random

import pytest

from game import FLEET, SIZE, Board, ComputerAI, halo_of, random_fleet, validate_fleet

VALID = [
    [[0, 0], [0, 1], [0, 2], [0, 3]], [[2, 0], [2, 1], [2, 2]], [[2, 4], [2, 5], [2, 6]],
    [[4, 0], [4, 1]], [[4, 3], [4, 4]], [[4, 6], [4, 7]],
    [[6, 0]], [[6, 2]], [[6, 4]], [[6, 6]],
]


def fleet():
    return [[c[:] for c in s] for s in VALID]


def test_valid_fleet():
    assert len(validate_fleet(fleet())) == 10


def test_wrong_fleet_composition():
    bad = fleet()[:-1]                      # не хватает однопалубного
    with pytest.raises(ValueError, match="состав"):
        validate_fleet(bad)
    bad = fleet()
    bad[6] = [[6, 0], [6, 1]]               # вместо 1×1 — двухпалубный
    with pytest.raises(ValueError):
        validate_fleet(bad)


def test_ship_out_of_field():
    bad = fleet()
    bad[6] = [[0, SIZE]]                    # столбец 10 — за полем
    with pytest.raises(ValueError, match="за пределами"):
        validate_fleet(bad)
    bad = fleet()
    bad[6] = [[-1, 5]]
    with pytest.raises(ValueError):
        validate_fleet(bad)


def test_ships_touching_by_side():
    bad = fleet()
    bad[6] = [[1, 0]]                       # прямо под четырёхпалубным (0,0)
    with pytest.raises(ValueError, match="касаться"):
        validate_fleet(bad)


def test_ships_touching_diagonally():
    bad = fleet()
    bad[6] = [[1, 4]]                       # касается углом четырёхпалубного (0,3)
    with pytest.raises(ValueError, match="касаться"):
        validate_fleet(bad)


def test_bent_ship_corner():
    bad = fleet()
    bad[1] = [[2, 0], [2, 1], [3, 1]]       # «уголок»
    with pytest.raises(ValueError, match="прямой"):
        validate_fleet(bad)


def test_ship_with_gap():
    bad = fleet()
    bad[1] = [[2, 0], [2, 1], [2, 3]]       # разрыв в линии
    with pytest.raises(ValueError, match="прямой"):
        validate_fleet(bad)


def test_overlapping_ships():
    bad = fleet()
    bad[6] = [[0, 0]]                       # поверх четырёхпалубного
    with pytest.raises(ValueError):
        validate_fleet(bad)


def test_shoot_and_sink():
    board = Board(validate_fleet(fleet()))
    assert board.shoot((9, 9)) == ("miss", [])
    assert board.shoot((4, 0)) == ("hit", [])
    result, cells = board.shoot((4, 1))
    assert result == "sunk" and cells == [(4, 0), (4, 1)]


def test_repeated_and_out_of_range_shot():
    board = Board(validate_fleet(fleet()))
    board.shoot((9, 9))
    with pytest.raises(ValueError, match="уже стреляли"):
        board.shoot((9, 9))
    with pytest.raises(ValueError, match="за пределы"):
        board.shoot((10, 0))


def test_halo_marked_after_sinking():
    board = Board(validate_fleet(fleet()))
    board.shoot((6, 0))                     # однопалубный — сразу «потоплен»
    for cell in halo_of([(6, 0)]):
        assert cell in board.shots          # клетки вокруг отмечены как «пустые»
        with pytest.raises(ValueError):
            board.shoot(cell)
    assert all(v == "miss" for r, c, v in board.view() if (r, c) in halo_of([(6, 0)]))


def test_hit_does_not_mark_halo_and_hides_ships():
    board = Board(validate_fleet(fleet()))
    board.shoot((0, 0))                     # ранен, но не потоплен
    assert board.view() == [[0, 0, "hit"]]  # непоражённые корабли в view не видны
    assert board.ships_left() == 10


def test_all_sunk():
    board = Board(validate_fleet(fleet()))
    assert not board.all_sunk()
    for ship in VALID:
        for r, c in ship:
            board.shoot((r, c))
    assert board.all_sunk() and board.ships_left() == 0


def test_random_fleet_is_always_valid():
    rng = random.Random(1)
    for _ in range(200):
        ships = validate_fleet(random_fleet(rng))
        assert sorted(map(len, ships), reverse=True) == FLEET


def test_ai_wins_without_repeating_shots():
    rng = random.Random(7)
    for _ in range(30):
        board = Board(validate_fleet(random_fleet(rng)))
        ai = ComputerAI(rng)
        for turn in range(SIZE * SIZE):
            board.shoot(ai.choose(board))   # повторный выстрел бросил бы ValueError
            if board.all_sunk():
                break
        assert board.all_sunk()


def test_ai_finishes_wounded_ship_by_neighbours():
    board = Board(validate_fleet(fleet()))
    board.shoot((2, 1))                     # ранили трёхпалубный в середину
    for _ in range(10):
        cell = ComputerAI().choose(board)
        assert cell in {(2, 0), (2, 2), (1, 1), (3, 1)}


def test_ai_uses_checkerboard_when_hunting():
    board = Board(validate_fleet(fleet()))
    for _ in range(20):
        r, c = ComputerAI().choose(board)
        assert (r + c) % 2 == 0
