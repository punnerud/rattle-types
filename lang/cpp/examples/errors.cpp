#include <stdexcept>

// rattle: (seats: int) -> 1 <= self <= 500
// rattle:trust it throws for a number that is no count of seats
int seats_of(int seats) {
    if (seats < 1 || seats > 500) {
        throw std::invalid_argument("seats");
    }
    return seats;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int each(int total, int seats) {
    try {
        int n = seats_of(seats);
        return total / n;
    } catch (const std::invalid_argument &e) {
        return 0;
    }
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int late(int total, int seats) {
    int n = 0;
    try {
        n = seats_of(seats);
    } catch (const std::invalid_argument &e) {
        n = 1;
    }
    return total / n;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int unsure(int total, int seats) { // want
    int n = 1;
    try {
        n = 0;
        n = seats_of(seats);
    } catch (const std::invalid_argument &e) {
        return total / n;
    }
    return total / n;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
int hidden(int total, int seats) {
    try {
        return total / seats; // want
    } catch (const std::invalid_argument &e) {
        return 0;
    }
}
