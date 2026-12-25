# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
def fa(seat):
    return seat.price // seat.count
# rattle: (seat: {price: int, count: int}) -> int
def fb(seat):
    return seat.price // seat.count # want
# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
def fc(seat): # want
    seat.count = 0
    return seat.price // seat.count
# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
def fd(seat):
    return fa(seat)
