"""Логика «Морского боя» (без сети — легко тестировать).

Здесь только правила: расстановка, выстрелы, генератор флота и простой ИИ.
"""
from __future__ import annotations

import random

SIZE = 10
FLEET = [4, 3, 3, 2, 2, 2, 1, 1, 1, 1]  # 1×4, 2×3, 3×2, 4×1

Cell = tuple[int, int]


def neighbours(cell: Cell) -> set[Cell]:
    r, c = cell
    return {
        (r + dr, c + dc)
        for dr in (-1, 0, 1) for dc in (-1, 0, 1)
        if (dr or dc) and 0 <= r + dr < SIZE and 0 <= c + dc < SIZE
    }


def halo_of(ship) -> set[Cell]:
    """Клетки вокруг корабля (включая диагонали), без самого корабля."""
    ship = set(ship)
    return set().union(*(neighbours(c) for c in ship)) - ship


def validate_fleet(raw: list[list[list[int]]]) -> list[frozenset[Cell]]:
    """Проверить расстановку. Возвращает корабли или бросает ValueError."""
    ships = [frozenset((int(r), int(c)) for r, c in ship) for ship in raw]
    if sorted((len(s) for s in ships), reverse=True) != FLEET:
        raise ValueError("Неверный состав флота")
    occupied: set[Cell] = set()
    for ship in ships:
        if any(not (0 <= r < SIZE and 0 <= c < SIZE) for r, c in ship):
            raise ValueError("Корабль за пределами поля")
        rows = {r for r, _ in ship}
        cols = {c for _, c in ship}
        straight = len(rows) == 1 or len(cols) == 1
        line = cols if len(rows) == 1 else rows
        if not straight or max(line) - min(line) + 1 != len(ship):
            raise ValueError("Корабль должен быть прямой линией без разрывов")
        if ship & occupied or halo_of(ship) & occupied:
            raise ValueError("Корабли не могут касаться друг друга, даже углами")
        occupied |= ship
    return ships


def random_fleet(rng: random.Random | None = None) -> list[list[list[int]]]:
    """Случайная корректная расстановка (в формате, который принимает validate_fleet)."""
    rng = rng or random
    while True:
        ships: list[list[Cell]] = []
        forbidden: set[Cell] = set()          # занятые клетки + «ореол» уже стоящих кораблей
        ok = True
        for size in FLEET:
            for _ in range(200):
                horizontal = rng.random() < 0.5
                r = rng.randrange(SIZE if horizontal else SIZE - size + 1)
                c = rng.randrange(SIZE - size + 1 if horizontal else SIZE)
                cells = [(r, c + i) if horizontal else (r + i, c) for i in range(size)]
                if any(x in forbidden for x in cells):
                    continue
                ships.append(cells)
                forbidden |= set(cells) | halo_of(cells)
                break
            else:
                ok = False
                break
        if ok:
            return [[list(x) for x in s] for s in ships]


class Board:
    def __init__(self, ships: list[frozenset[Cell]]):
        self.ships = ships
        self.hits: set[Cell] = set()
        self.shots: set[Cell] = set()

    def shoot(self, cell: Cell) -> tuple[str, list[Cell]]:
        """Выстрел по полю. Возвращает (miss|hit|sunk, клетки потопленного корабля)."""
        r, c = cell
        if not (0 <= r < SIZE and 0 <= c < SIZE):
            raise ValueError("Выстрел за пределы поля")
        if cell in self.shots:
            raise ValueError("Сюда уже стреляли")
        self.shots.add(cell)
        for ship in self.ships:
            if cell in ship:
                self.hits.add(cell)
                if ship <= self.hits:
                    # клетки вокруг потопленного корабля тоже считаются «прострелянными»
                    self.shots |= halo_of(ship)
                    return "sunk", sorted(ship)
                return "hit", []
        return "miss", []

    def all_sunk(self) -> bool:
        return all(ship <= self.hits for ship in self.ships)

    # ---- вспомогательное для сервера -------------------------------------
    def sunk_cells(self) -> set[Cell]:
        return set().union(*(s for s in self.ships if s <= self.hits))

    def ships_left(self) -> int:
        return sum(1 for s in self.ships if not s <= self.hits)

    def free_cells(self) -> list[Cell]:
        return [(r, c) for r in range(SIZE) for c in range(SIZE) if (r, c) not in self.shots]

    def view(self) -> list[list]:
        """Что известно о поле тому, кто по нему стрелял: [[r, c, miss|hit|sunk], ...].
        Корабли, в которые не попали, здесь НЕ видны."""
        sunk = self.sunk_cells()
        return [
            [r, c, "sunk" if (r, c) in sunk else "hit" if (r, c) in self.hits else "miss"]
            for (r, c) in sorted(self.shots)
        ]


class ComputerAI:
    """Простой ИИ: охота «в шахматном порядке», после попадания — добивание по соседним клеткам.
    Клетки вокруг потопленных кораблей не трогает (они уже в board.shots)."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random

    def choose(self, board: Board) -> Cell:
        sunk = board.sunk_cells()
        wounded = {c for c in board.hits if c not in sunk}
        free = set(board.free_cells())
        if not free:
            raise ValueError("Нет свободных клеток")
        if wounded:
            cand = self._finish(wounded, free)
            if cand:
                return self.rng.choice(sorted(cand))
        parity = [c for c in sorted(free) if (c[0] + c[1]) % 2 == 0]
        return self.rng.choice(parity or sorted(free))

    @staticmethod
    def _finish(wounded: set[Cell], free: set[Cell]) -> set[Cell]:
        cand: set[Cell] = set()
        for r, c in wounded:
            aligned = False
            for dr, dc in ((0, 1), (1, 0)):
                if (r + dr, c + dc) in wounded or (r - dr, c - dc) in wounded:
                    aligned = True          # уже знаем направление — продолжаем линию с обоих концов
                    for s in (1, -1):
                        rr, cc = r, c
                        while (rr + s * dr, cc + s * dc) in wounded:
                            rr, cc = rr + s * dr, cc + s * dc
                        nxt = (rr + s * dr, cc + s * dc)
                        if nxt in free:
                            cand.add(nxt)
            if not aligned:
                for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                    if (r + dr, c + dc) in free:
                        cand.add((r + dr, c + dc))
        return cand
