"""What a crossing costs, in øre. All of it is covered."""
from typing import Annotated, Optional

SEATS = 120
Seats = Annotated[int, "1 <= self <= SEATS"]
Percent = Annotated[int, "0 <= self <= 100"]
Minutes = Annotated[int, "self > 0"]


def to_seats(n: int) -> Optional[Seats]:
    return n if 1 <= n <= SEATS else None


def to_percent(n: int) -> Optional[Percent]:
    return n if 0 <= n <= 100 else None


def fare(base: int, off: Percent) -> int:
    return base * (100 - off) // 100


def each(total: int, seats: Seats) -> int:
    return total // seats


def fill(sold: int, seats: Seats) -> Percent:
    if sold <= 0:
        return 0
    if sold >= seats:
        return 100
    p = sold * 100 // seats
    return p if 0 <= p <= 100 else 100


def speed(metres: int, minutes: Minutes) -> int:
    return metres * 60 // minutes


# rattle:safe
def cheapest(fares: list[int]) -> Optional[int]:
    if len(fares) == 0:
        return None
    best = fares[0]
    for f in fares:
        if f < best:
            best = f
    return best
