<?php
class Trip {
    private int $seats = 1;
    private int $used = 0;

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    public function each(int $total): int {
        return intdiv($total, $this->seats);
    }

    // rattle: (this: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    public function empty(int $total): int {
        return intdiv($total, $this->seats);  // want
    }

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
    public function left(): int {
        return max($this->seats - $this->used, 0);
    }

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
    public function over(): int {
        return $this->seats - 1;  // want
    }
}
