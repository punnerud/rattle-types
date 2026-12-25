const Seat = struct { price: i64, count: i64 };
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
fn fa(seat: Seat) i64 {
    return @divTrunc(seat.price, seat.count);
}
// rattle: (seat: {price: int, count: int}) -> int
fn fb(seat: Seat) i64 {
    return @divTrunc(seat.price, seat.count); // want
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
fn fc(seat: Seat) i64 { // want
    seat.count = 0;
    return @divTrunc(seat.price, seat.count);
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
fn fd(seat: Seat) i64 {
    return fa(seat);
}
