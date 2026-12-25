# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
def fa(seat)
  seat.price / seat.count
end
# rattle: (seat: {price: int, count: int}) -> int
def fb(seat)
  seat.price / seat.count # want
end
# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
def fd(seat)
  fa(seat)
end
