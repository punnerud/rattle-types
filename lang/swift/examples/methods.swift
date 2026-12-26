struct Trip {
    let seats: Int
    let used: Int

    // rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    func each(total: Int) -> Int {
        return total / self.seats
    }

    // rattle: (self: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    func empty(total: Int) -> Int {
        return total / self.seats  // want
    }

    // rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
    func left() -> Int {
        return max(self.seats - self.used, 0)
    }

    // rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
    func over() -> Int {
        return self.seats - 1  // want
    }
}
