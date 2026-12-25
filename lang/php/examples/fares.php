<?php
// rattle: (base: Money, off: Percent) -> Money
function fare(int $base, int $off): int {
    return intdiv($base * (100 - $off), 100);
}

// rattle: (total: Money, seats: Seats) -> int
function each_(int $total, int $seats): int {
    return intdiv($total, $seats);
}

// rattle: (sold: Count, seats: Seats) -> Percent
function fill(int $sold, int $seats): int {
    if ($sold >= $seats) { return 100; }
    $p = intdiv($sold * 100, $seats);
    return $p <= 100 ? $p : 100;
}

// rattle: (start: Hour, hours: Count) -> Hour
function arrival(int $start, int $hours): int {
    return ($start + $hours) % 24;
}

// rattle: (base: Money, people: int) -> int
function share(int $base, int $people): int {
    if ($people > 500) { return 0; }
    return each_(fare($base, 50), $people); // want
}

// rattle: (total: Money, people: int) -> int
function split(int $total, int $people): int {
    return intdiv($total, $people); // want
}
