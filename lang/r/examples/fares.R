# rattle: (base: Money, off: Percent) -> Money
fare <- function(base, off) {
  (base * (100L - off)) %/% 100L
}

# rattle: (total: Money, seats: Seats) -> int
each <- function(total, seats) {
  total %/% seats
}

# rattle: (sold: Count, seats: Seats) -> Percent
fill <- function(sold, seats) {
  if (sold >= seats) return(100L)
  p <- (sold * 100L) %/% seats
  if (p <= 100L) p else 100L
}

# rattle: (start: Hour, hours: Count) -> Hour
arrival <- function(start, hours) {
  (start + hours) %% 24L
}

# rattle: (base: Money, people: int) -> int
share <- function(base, people) {
  if (people > 500L) return(0L)
  each(fare(base, 50L), people) # want
}

# rattle: (total: Money, people: int) -> int
split <- function(total, people) {
  total %/% people # want
}
