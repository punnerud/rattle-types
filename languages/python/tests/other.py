"""Called by the other files here."""
from typing import Annotated

Small = Annotated[int, "-5 <= self <= 5 and self != 0"]
LIMIT = 10
WORD = "limit"


def bare(x: int) -> int:
    return 10 // x


def typed(n: Small) -> int:
    return 10 // n


# rattle:safe
def safe(x: int) -> int:
    return x + 1


# rattle:trust x comes from a table without zeros
def trusted(x: int) -> int:
    return 10 // x


def untyped(x):
    return x
