from __future__ import annotations

import random

import pytest

from db import elo_update
from game import neighbours, random_fleet, validate_fleet


@pytest.mark.parametrize("seed", range(10))
def test_generated_fleet_is_valid_for_many_seeded_inputs(seed):
    fleet = random_fleet(random.Random(seed))
    ships = validate_fleet(fleet)
    assert len(ships) == 10
    assert sorted(map(len, ships), reverse=True) == [4, 3, 3, 2, 2, 2, 1, 1, 1, 1]


@pytest.mark.parametrize(
    ("cell", "expected_count"),
    [((0, 0), 3), ((0, 9), 3), ((9, 0), 3), ((9, 9), 3), ((0, 5), 5), ((9, 5), 5), ((5, 0), 5), ((5, 9), 5)],
)
def test_neighbours_respect_board_edges(cell, expected_count):
    result = neighbours(cell)
    assert len(result) == expected_count
    assert all(0 <= row < 10 and 0 <= col < 10 for row, col in result)
    assert cell not in result


@pytest.mark.parametrize(
    ("ra", "rb", "score", "expected_a", "expected_b"),
    [
        (1000, 1000, 1.0, 1016, 984),
        (1000, 1000, 0.0, 984, 1016),
        (1000, 1000, 0.5, 1000, 1000),
        (1400, 1000, 1.0, 1403, 997),
        (1000, 1400, 1.0, 1029, 1371),
    ],
)
def test_elo_update_boundary_and_upset_cases(ra, rb, score, expected_a, expected_b):
    assert elo_update(ra, rb, score) == (expected_a, expected_b)
