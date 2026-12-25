// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
function fa(seat: Seat): number {
    return Math.trunc(seat.price / seat.count);
}
// rattle: (seat: {price: int, count: int}) -> int
function fb(seat: Seat): number {
    return Math.trunc(seat.price / seat.count); // want
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
function fc(seat: Seat): number { // want
    seat.count = 0;
    return Math.trunc(seat.price / seat.count);
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
function fd(seat: Seat): number {
    return fa(seat);
}
