# rattle: (base: Money, off: Percent) -> Money
def fare(base, off)
  base * (100 - off) / 100
end

# rattle: (total: Money, seats: Seats) -> int
def each(total, seats)
  total / seats
end

# rattle: (sold: Count, seats: Seats) -> Percent
def fill(sold, seats)
  return 100 if sold >= seats
  p = sold * 100 / seats
  p <= 100 ? p : 100
end

# rattle: (start: Hour, hours: Count) -> Hour
def arrival(start, hours)
  (start + hours) % 24
end

# rattle: (base: Money, people: int) -> int
def share(base, people)
  if people > 500
    0
  else
    each(fare(base, 50), people) # want
  end
end

# rattle: (total: Money, people: int) -> int
def split(total, people)
  total / people # want
end
