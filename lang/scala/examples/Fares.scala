object Fares {
  // rattle: (base: Money, off: Percent) -> Money
  def fare(base: Int, off: Int): Int = base * (100 - off) / 100

  // rattle: (total: Money, seats: Seats) -> int
  def each(total: Int, seats: Int): Int = total / seats

  // rattle: (sold: Count, seats: Seats) -> Percent
  def fill(sold: Int, seats: Int): Int = {
    if (sold >= seats) { return 100 }
    val p = sold * 100 / seats
    if (p <= 100) p else 100
  }

  // rattle: (start: Hour, hours: Count) -> Hour
  def arrival(start: Int, hours: Int): Int = {
    (start + hours) % 24
  }

  // rattle: (base: Money, people: int) -> int
  def share(base: Int, people: Int): Int = {
    if (people > 500) { return 0 }
    each(fare(base, 50), people) // want
  }

  // rattle: (total: Money, people: int) -> int
  def split(total: Int, people: Int): Int = {
    total / people // want
  }
}
