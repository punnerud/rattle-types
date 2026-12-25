"""Orders from a file, and the plan of the day."""
import json
from pathlib import Path

from bakery.recipes import scale_all, start, to_portions, trays

BOOK = {"buns": {"for": 12, "grams": {"flour": 500, "milk": 300, "butter": 75}}, "loaf": {"for": 0, "grams": {"flour": 800}}}


# rattle:weak
def load(folder):
    found = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            found.append(json.loads(path.read_text()))
        except ValueError:
            continue
    return found


# rattle:weak
def shopping(order):
    recipe = BOOK[order["what"]]
    wanted = to_portions(order["portions"])
    if wanted is None:
        return None
    return scale_all(recipe["grams"], recipe["for"], wanted)  # want


# rattle:weak
def shopping_right(order):
    recipe = BOOK[order["what"]]
    wanted, written_for = to_portions(order["portions"]), to_portions(recipe["for"])
    if wanted is None or written_for is None:
        return None
    return scale_all(recipe["grams"], written_for, wanted)


# rattle:weak
def oven(orders, per_tray: int, ovens: int):
    buns = sum(o["portions"] for o in orders if o["what"] == "buns")
    return trays(buns, per_tray) // ovens  # want


# rattle:weak
def oven_right(orders, per_tray: int, ovens: int):
    buns = sum(o["portions"] for o in orders if o["what"] == "buns")
    if ovens < 1 or not 1 <= per_tray <= 60:
        return None
    return trays(buns, per_tray) // ovens


# rattle:weak
def alarm(order):
    ready = int(order["ready"])
    print("ready at", ready)
    return start(ready, 4)  # want


# rattle:weak
def average(orders):
    total = 0
    for o in orders:
        total += o["portions"]
    return total // len(orders)
