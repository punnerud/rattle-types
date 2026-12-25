"""Ready types with conditions. To Python, mypy and Pyright each is `int`; `rtcheck types` checks the condition.

Copy this file into your project, or write your own: it uses nothing that you cannot use yourself.
"""
from typing import Annotated

NonZero = Annotated[int, "self != 0"]
Positive = Annotated[int, "self > 0"]
Natural = Annotated[int, "self >= 0"]
Percent = Annotated[int, "0 <= self <= 100"]
Port = Annotated[int, "1 <= self <= 65535"]
Month = Annotated[int, "1 <= self <= 12"]
Hour = Annotated[int, "0 <= self <= 23"]
Minute = Annotated[int, "0 <= self <= 59"]
Second = Annotated[int, "0 <= self <= 59"]


# Each of these tests a number from outside, and gives None if it does not fit.

def to_non_zero(x: int) -> NonZero | None:
    return x if x != 0 else None


def to_positive(x: int) -> Positive | None:
    return x if x > 0 else None


def to_natural(x: int) -> Natural | None:
    return x if x >= 0 else None


def to_percent(x: int) -> Percent | None:
    return x if 0 <= x <= 100 else None


def to_port(x: int) -> Port | None:
    return x if 1 <= x <= 65535 else None


def to_month(x: int) -> Month | None:
    return x if 1 <= x <= 12 else None


def to_hour(x: int) -> Hour | None:
    return x if 0 <= x <= 23 else None


def to_minute(x: int) -> Minute | None:
    return x if 0 <= x <= 59 else None


def to_second(x: int) -> Second | None:
    return x if 0 <= x <= 59 else None
