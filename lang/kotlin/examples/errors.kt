// rattle: (seats: int) -> 1 <= self <= 500
// rattle:trust it throws for a number that is no count of seats
fun seatsOf(seats: Int): Int {
    if (seats < 1 || seats > 500) {
        throw IllegalArgumentException("seats")
    }
    return seats
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
fun each(total: Int, seats: Int): Int {
    try {
        var n = seatsOf(seats)
        return total / n
    } catch (e: IllegalArgumentException) {
        return 0
    }
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
fun late(total: Int, seats: Int): Int {
    var n = 0
    try {
        n = seatsOf(seats)
    } catch (e: IllegalArgumentException) {
        n = 1
    }
    return total / n
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
fun unsure(total: Int, seats: Int): Int { // want
    var n = 1
    try {
        n = 0
        n = seatsOf(seats)
    } catch (e: IllegalArgumentException) {
        return total / n
    }
    return total / n
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
fun hidden(total: Int, seats: Int): Int {
    try {
        return total / seats // want
    } catch (e: IllegalArgumentException) {
        return 0
    }
}
