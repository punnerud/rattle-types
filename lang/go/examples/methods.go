package examples

type Trip struct{ seats, used int }

// rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
func (self Trip) each(total int) int {
    return total / self.seats
}

// rattle: (self: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
func (self Trip) empty(total int) int {
    return total / self.seats  // want
}

// rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
func (self Trip) left() int {
    return max(self.seats - self.used, 0)
}

// rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
func (self Trip) over() int {
    return self.seats - 1  // want
}
