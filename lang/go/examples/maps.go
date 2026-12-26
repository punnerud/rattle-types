package examples

// rattle: (prices: [text: Money], name: text) -> Money
func price(prices map[string]int, name string) int {
	return prices[name] // 0 if the name is not there, and 0 is a Money
}

// rattle: (seats: [text: 1 <= self <= 500], total: Money, name: text) -> int
func seatPrice(seats map[string]int, total int, name string) int {
	return total / seats[name] // want
}
