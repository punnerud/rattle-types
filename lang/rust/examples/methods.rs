struct Trip { seats: i32, used: i32 }

impl Trip {
    // rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    fn each(&self, total: i32) -> i32 {
        total / self.seats
    }

    // rattle: (self: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    fn empty(&self, total: i32) -> i32 {
        total / self.seats  // want
    }

    // rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
    fn left(&self) -> i32 {
        if self.seats > self.used { self.seats - self.used } else { 0 }
    }

    // rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
    fn over(&self) -> i32 {
        self.seats - 1  // want
    }
}
