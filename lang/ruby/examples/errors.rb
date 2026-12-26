# rattle: (seats: int) -> 1 <= self <= 500
# rattle:trust it raises for a number that is no count of seats
def seats_of(seats)
  if seats < 1 || seats > 500
    raise ArgumentError
  end
  return seats
end

# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def each(total, seats)
  begin
    n = seats_of(seats)
    return total / n
  rescue ArgumentError => e
    return 0
  end
end

# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def late(total, seats)
  n = 0
  begin
    n = seats_of(seats)
  rescue ArgumentError
    n = 1
  end
  return total / n
end

# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def unsure(total, seats) # want
  n = 1
  begin
    n = 0
    n = seats_of(seats)
  rescue ArgumentError
    return total / n
  end
  return total / n
end

# rattle: (total: 0 <= self <= 1000, seats: int) -> int
def hidden(total, seats)
  begin
    return total / seats # want
  rescue ZeroDivisionError
    return 0
  end
end
