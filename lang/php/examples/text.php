<?php
// rattle: (name: text) -> text
function label(string $name): string {
    return "seat " . $name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function rate(int $total, int $n, string $kind): int {
    if ($kind === "group") {
        return intdiv($total, $n); // want
    }
    return $total;
}
