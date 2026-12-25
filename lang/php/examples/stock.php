<?php
// rattle: (xs: [Money], i: int) -> int
function at(array $xs, int $i): int {
    if ($i < 0 || $i >= count($xs)) { return -1; }
    return $xs[$i];
}

// rattle: (xs: [Money]) -> int
function best(array $xs): int {
    $most = 0;
    foreach ($xs as $x) {
        if ($x > $most) { $most = $x; }
    }
    return $most;
}

// rattle: (xs: [Money]) -> int
function capped(array $xs): int {
    $sum = 0;
    for ($i = 0; $i < count($xs); $i++) {
        if ($sum <= 1000000) { $sum += $xs[$i]; }
    }
    return $sum;
}

// rattle: (xs: [Money]) -> int
function last(array $xs): int {
    return $xs[count($xs) - 1]; // want
}

// rattle: (sum: Money, xs: [Money]) -> int
function mean(int $sum, array $xs): int {
    return intdiv($sum, count($xs)); // want
}
