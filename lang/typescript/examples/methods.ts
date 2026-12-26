class Trip {
    seats: number = 1;
    used: number = 0;

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    each(total: number): number {
        return Math.trunc(total / this.seats);
    }

    // rattle: (this: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    empty(total: number): number {
        return Math.trunc(total / this.seats);  // want
    }

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
    left(): number {
        return Math.max(this.seats - this.used, 0);
    }

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
    over(): number {
        return this.seats - 1;  // want
    }
}
