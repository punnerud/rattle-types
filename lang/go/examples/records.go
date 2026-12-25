package examples
type Seat struct{ price, count int }
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
func fa(seat Seat) int {
    return seat.price / seat.count
}
// rattle: (seat: {price: int, count: int}) -> int
func fb(seat Seat) int {
    return seat.price / seat.count // want
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
func fc(seat Seat) int { // want
    seat.count = 0
    return seat.price / seat.count
}
// rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
func fd(seat Seat) int {
    return fa(seat)
}
