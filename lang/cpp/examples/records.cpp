struct Seat { int price; int count; };
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
int fa(const Seat &seat) {
    return seat.price / seat.count;
}
// rattle: (seat: {price: int, count: int}) -> int
int fb(const Seat &seat) {
    return seat.price / seat.count; // want
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
int fc(const Seat &seat) { // want
    seat.count = 0;
    return seat.price / seat.count;
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
int fd(const Seat &seat) {
    return fa(seat);
}
