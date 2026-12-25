"""The ticket desk: a database, and requests as dictionaries."""
import json
import sqlite3

from ferry.fares import cheapest, each, fare, fill, speed, to_percent, to_seats


# rattle:weak
def open_shop():
    db = sqlite3.connect(":memory:")
    db.execute("create table crossing (id integer primary key, name text, seats integer, sold integer, metres integer, minutes integer)")
    db.executemany("insert into crossing values (?, ?, ?, ?, ?, ?)", [(1, "Nordvik-Solholm", 80, 20, 9000, 25), (2, "Solholm-Ytterby", 0, 0, 4000, 0)])
    return db


# rattle:weak
def quote(db, body: str, people: int):
    asked = json.loads(body)
    row = db.execute("select seats, sold from crossing where id = ?", (asked["crossing"],)).fetchone()
    off = to_percent(int(asked.get("off", 0)))
    if off is None:
        return {"status": 400}
    total = fare(12000, off) * people
    return {"status": 200, "total": total, "each": total // people, "left": row[0] - row[1]}  # want


# rattle:weak
def quote_right(db, body: str, people: int):
    asked = json.loads(body)
    off = to_percent(int(asked.get("off", 0)))
    seats = to_seats(people)
    if off is None or seats is None:
        return {"status": 400}
    total = fare(12000, off) * people
    return {"status": 200, "total": total, "each": each(total, seats)}


# rattle:weak
def board(db, crossing: int):
    seats, sold = db.execute("select seats, sold from crossing where id = ?", (crossing,)).fetchone()
    return f"{fill(sold, seats)} % full"  # want


# rattle:weak
def timetable(db):
    out = []
    for name, metres, minutes in db.execute("select name, metres, minutes from crossing order by id"):
        out.append((name, speed(metres, minutes)))  # want
    return out


class Desk:
    """One till, with its queue."""

    def __init__(self, db):
        self.db, self.queue = db, []

    # rattle:weak
    def share_tip(self, tip: int, staff: int):
        self.queue.append(tip)
        return tip // staff  # want

    # rattle:weak
    def next(self):
        return self.queue.pop(0)

    # rattle:weak
    def best_offer(self, fares: list[int]):
        self.queue.clear()
        best = cheapest(fares)
        return "none" if best is None else f"{best // 100} kr"
