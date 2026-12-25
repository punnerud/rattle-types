"""Scaling of recipes, and what a tray holds. All of it is covered."""
from typing import Annotated, Optional

Portions = Annotated[int, "1 <= self <= 500"]
Tray = Annotated[int, "1 <= self <= 60"]
Hour = Annotated[int, "0 <= self <= 23"]


def to_portions(n: int) -> Optional[Portions]:
    return n if 1 <= n <= 500 else None


def scale(grams: int, written_for: Portions, wanted: Portions) -> int:
    return grams * wanted // written_for


def trays(buns: int, tray: Tray) -> int:
    return (buns + tray - 1) // tray


def scale_all(grams: dict[str, int], written_for: Portions, wanted: Portions) -> dict[str, int]:
    return {name: scale(g, written_for, wanted) for name, g in grams.items()}


def start(ready: Hour, hours: int) -> Hour:
    return (ready - hours) % 24


def middle(weights: list[int]) -> int:
    return weights[len(weights) // 2]  # want


def plan(weights: list[int], tray: Tray) -> int:
    return trays(middle(weights), tray)
