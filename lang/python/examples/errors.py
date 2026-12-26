# rattle: (seats: int) -> 1 <= self <= 500
# rattle:trust it raises for a number that is no count of seats
def seats_of(seats):
    if seats < 1 or seats > 500:
        raise ValueError("seats")
    return seats


# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def each(total, seats):
    try:
        n = seats_of(seats)
        return total // n
    except ValueError as e:
        return 0


# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def late(total, seats):
    n = 0
    try:
        n = seats_of(seats)
    except ValueError:
        n = 1
    return total // n


# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def unsure(total, seats):  # want
    n = 1
    try:
        n = 0
        n = seats_of(seats)
    except ValueError:
        return total // n
    return total // n


# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def hidden(total, seats):
    try:
        return total // seats  # want
    except ZeroDivisionError:
        return 0
