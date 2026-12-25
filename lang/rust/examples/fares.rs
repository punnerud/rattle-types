// rattle: (base: Money, off: Percent) -> Money
pub fn fare(base: i64, off: i64) -> i64 {
    base * (100 - off) / 100
}

// rattle: (total: Money, seats: Seats) -> int
pub fn each(total: i64, seats: i64) -> i64 {
    total / seats
}

// rattle: (sold: Count, seats: Seats) -> Percent
pub fn fill(sold: i64, seats: i64) -> i64 {
    if sold >= seats { return 100; }
    let p = sold * 100 / seats;
    if p <= 100 { p } else { 100 }
}

// rattle: (start: Hour, hours: Count) -> Hour
pub fn arrival(start: i64, hours: i64) -> i64 {
    (start + hours) % 24
}

// rattle: (base: Money, people: int) -> int
pub fn share(base: i64, people: i64) -> i64 {
    if people > 500 { return 0; }
    each(fare(base, 50), people) // want
}

// rattle: (total: Money, people: int) -> int
pub fn split(total: i64, people: i64) -> i64 {
    total / people // want
}
