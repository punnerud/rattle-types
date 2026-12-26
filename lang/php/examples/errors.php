<?php
// rattle: (seats: int) -> 1 <= self <= 500
// rattle:trust it throws for a number that is no count of seats
function seats_of(int $seats): int {
    if ($seats < 1 || $seats > 500) {
        throw new InvalidArgumentException("seats");
    }
    return $seats;
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function each(int $total, int $seats): int {
    try {
        $n = seats_of($seats);
        return intdiv($total, $n);
    } catch (InvalidArgumentException $e) {
        return 0;
    }
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function late(int $total, int $seats): int {
    $n = 0;
    try {
        $n = seats_of($seats);
    } catch (InvalidArgumentException $e) {
        $n = 1;
    }
    return intdiv($total, $n);
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function unsure(int $total, int $seats): int { // want
    $n = 1;
    try {
        $n = 0;
        $n = seats_of($seats);
    } catch (InvalidArgumentException $e) {
        return intdiv($total, $n);
    }
    return intdiv($total, $n);
}

// rattle: (total: 0 <= self <= 1000, seats: int) -> int
function hidden(int $total, int $seats): int {
    try {
        return intdiv($total, $seats); // want
    } catch (InvalidArgumentException $e) {
        return 0;
    }
}
