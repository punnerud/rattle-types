class Trip:
    # rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    def each(self, total):
        return total // self.seats

    # rattle: (self: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    def empty(self, total):
        return total // self.seats  # want

    # rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
    def left(self):
        return max(self.seats - self.used, 0)

    # rattle: (self: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
    def over(self):
        return self.seats - 1  # want
