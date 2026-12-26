// rattle: (seats: int) -> 1 <= self <= 500
// rattle:trust it throws for a number that is no count of seats
int seatsOf(int seats) {
    if (seats < 1 || seats > 500) {
        throw ArgumentError("seats");
    }
    return seats;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int each(int total, int seats) {
    try {
        int n = seatsOf(seats);
        return total ~/ n;
    } catch (e) {
        return 0;
    }
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int late(int total, int seats) {
    int n = 0;
    try {
        n = seatsOf(seats);
    } catch (e) {
        n = 1;
    }
    return total ~/ n;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int unsure(int total, int seats) { // want
    int n = 1;
    try {
        n = 0;
        n = seatsOf(seats);
    } catch (e) {
        return total ~/ n;
    }
    return total ~/ n;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int hidden(int total, int seats) {
    try {
        return total ~/ seats; // want
    } catch (e) {
        return 0;
    }
}
