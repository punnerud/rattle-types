<?php
// rattle: (prices: [text: Money], name: text) -> Money
function price(array $prices, string $name): int {
    if (isset($prices[$name])) { return $prices[$name]; }
    return $prices["other"] ?? 0;
}

// rattle: (prices: [text: Money], name: text) -> Money
function sure(array $prices, string $name): int {
    return $prices[$name]; // want
}
