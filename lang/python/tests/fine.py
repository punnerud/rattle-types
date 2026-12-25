"""Ordinary code with Rattle types: nothing here may have an error."""
import json
from typing import Annotated, Optional

import other
from other import LIMIT, typed
from ..rattle_num import Natural, NonZero, Percent, to_non_zero, to_percent

Seats = Annotated[int, "1 <= self <= LIMIT * 4"]
FIRST: Seats = 1


def share(total: int, n: NonZero) -> int:
    return total // n + total % n


def safe_index(xs: list[int], i: int, n: NonZero) -> int:
    if i < 0 or i >= len(xs):
        return 0
    return xs[i] // n


def total(xs: list[int], n: NonZero) -> int:
    t = 0
    for x in xs:
        t += x
    for i in range(len(xs)):
        t += xs[i]
    for i, x in enumerate(xs):
        t += x * i
    i = 0
    while i < len(xs):
        t += xs[i]
        i += 1
    return t // n


def rating(points: int, most: int) -> Percent:
    if most <= 0 or points < 0 or points > most:
        return 0
    p = to_percent(points * 100 // most)
    return p if p is not None else 100


def words(s: str, n: Natural) -> str:
    out: list[str] = []
    for w in s.strip().lower().split():
        out.append(w[:n])
    return ", ".join(out) + f" ({len(out)} of {n})"


def count(xs: list[str], n: NonZero) -> dict[str, int]:
    d: dict[str, int] = {}
    for x in xs:
        d[x] = d.get(x, 0) + n
    return {k: v * 2 for k, v in d.items() if v > 1}


def never(p: Percent) -> int:
    if p > 100:
        raise ValueError("cannot be")
    assert p >= 0
    return p


def maybe(n: Optional[NonZero], xs: list[int]) -> int:
    if n is None:
        return 0
    return sum(x // n for x in xs)


def helper(x: int) -> int:
    return deeper(x) + 1


def deeper(x: int) -> int:
    return 100 // x if x != 0 else 0


def across(n: NonZero, x: int) -> int:
    return helper(x) + other.safe(n) + other.trusted(n) + typed(1) + typed(n=-LIMIT // 5)


def first(n: NonZero, xs: list[int]) -> int:
    if not xs:
        return n
    return xs[0] + xs[-1]


def pairs(n: NonZero, a: list[int], b: list[int]) -> list[int]:
    m = min(len(a), len(b))
    return [a[i] * b[i] // n for i in range(m)] + [x + y for x, y in zip(a, b)]


def floats(n: NonZero, x: float) -> float:
    return x / 2.0 + n / n


# rattle:trust printing does not raise here
def show(n: NonZero) -> None:
    print(n)


def shows(n: NonZero) -> None:
    show(n)


# ---- code without Rattle types: anything goes, as long as the values that it gives are shown

def load(path):
    with open(path) as f:
        d = json.load(f)
    x = d["n"]
    if isinstance(x, int) and x != 0:
        return share(100, x)
    return d["other"]


def from_text(s: str):
    n = to_non_zero(int(s))
    if n is None:
        raise ValueError(s)
    return share(1, n)


def plain(xs, i):
    return xs[i] / i


def shadows(typed, x):
    return typed(x)


class Shop:
    def buy(self, x: int):
        if 0 < x <= 5:
            return typed(x)
        return self.missing


print(share(100, 3) + typed(LIMIT // 2))

try:
    import tomllib
except ImportError:
    tomllib = None

if __name__ == "__main__":
    print(share(1, 1))
