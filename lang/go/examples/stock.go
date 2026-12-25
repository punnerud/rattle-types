package examples

// rattle: (xs: [Money], i: int) -> int
func at(xs []int, i int) int {
	if i < 0 || i >= len(xs) {
		return -1
	}
	return xs[i]
}

// rattle: (xs: [Money]) -> int
func best(xs []int) int {
	most := 0
	for _, x := range xs {
		if x > most {
			most = x
		}
	}
	return most
}

// rattle: (xs: [Money]) -> int
func capped(xs []int) int {
	sum := 0
	for i := 0; i < len(xs); i++ {
		if sum <= 1000000 {
			sum += xs[i]
		}
	}
	return sum
}

// rattle: (xs: [Money]) -> int
func last(xs []int) int {
	return xs[len(xs)-1] // want
}

// rattle: (sum: Money, xs: [Money]) -> int
func mean(sum int, xs []int) int {
	return sum / len(xs) // want
}
