// rattle: (base: Money, off: Percent) -> Money
func fare(_ base: Int, _ off: Int) -> Int {
    return base * (100 - off) / 100
}

// rattle: (total: Money, seats: Seats) -> int
func perSeat(_ total: Int, _ seats: Int) -> Int {
    total / seats
}

// rattle: (sold: Count, seats: Seats) -> Percent
func fill(_ sold: Int, _ seats: Int) -> Int {
    guard sold < seats else { return 100 }
    let p = sold * 100 / seats
    return p <= 100 ? p : 100
}

// rattle: (start: Hour, hours: Count) -> Hour
func arrival(_ start: Int, _ hours: Int) -> Int {
    return (start + hours) % 24
}

// rattle: (base: Money, people: int) -> int
func share(_ base: Int, _ people: Int) -> Int {
    if people > 500 { return 0 }
    return perSeat(fare(base, 50), people) // want
}

// rattle: (total: Money, people: int) -> int
func split(_ total: Int, _ people: Int) -> Int {
    return total / people // want
}
