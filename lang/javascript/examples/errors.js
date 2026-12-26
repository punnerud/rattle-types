// rattle: (seats: int) -> 1 <= self <= 500
// rattle:trust it throws for a number that is no count of seats
function seatsOf(seats) {
    if (seats < 1 || seats > 500) {
        throw new Error("seats");
    }
    return seats;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function each(total, seats) {
    try {
        let n = seatsOf(seats);
        return Math.trunc(total / n);
    } catch (e) {
        return 0;
    }
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function late(total, seats) {
    let n = 0;
    try {
        n = seatsOf(seats);
    } catch (e) {
        n = 1;
    }
    return Math.trunc(total / n);
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function unsure(total, seats) { // want
    let n = 1;
    try {
        n = 0;
        n = seatsOf(seats);
    } catch (e) {
        return Math.trunc(total / n);
    }
    return Math.trunc(total / n);
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function hidden(total, seats) {
    try {
        return Math.trunc(total / seats); // want
    } catch (e) {
        return 0;
    }
}
