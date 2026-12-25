// rattle: (base: Money, off: Percent) -> Money
fun fare(base: Int, off: Int): Int {
    return base * (100 - off) / 100
}

// rattle: (total: Money, seats: Seats) -> int
fun each(total: Int, seats: Int): Int = total / seats

// rattle: (sold: Count, seats: Seats) -> Percent
fun fill(sold: Int, seats: Int): Int {
    if (sold >= seats) return 100
    val p = sold * 100 / seats
    return if (p <= 100) p else 100
}

// rattle: (start: Hour, hours: Count) -> Hour
fun arrival(start: Int, hours: Int): Int {
    return (start + hours) % 24
}

// rattle: (base: Money, people: int) -> int
fun share(base: Int, people: Int): Int {
    if (people > 500) return 0
    return each(fare(base, 50), people) // want
}

// rattle: (total: Money, people: int) -> int
fun split(total: Int, people: Int): Int {
    return total / people // want
}
