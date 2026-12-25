// rattle: (xs: [Money], i: int) -> int
func at(_ xs: [Int], _ i: Int) -> Int {
    if i < 0 || i >= xs.count { return -1 }
    return xs[i]
}

// rattle: (xs: [Money]) -> int
func best(_ xs: [Int]) -> Int {
    var most = 0
    for x in xs {
        if x > most { most = x }
    }
    return most
}

// rattle: (xs: [Money]) -> int
func capped(_ xs: [Int]) -> Int {
    var sum = 0
    for i in 0..<xs.count {
        if sum <= 1000000 { sum += xs[i] }
    }
    return sum
}

// rattle: (xs: [Money]) -> int
func last(_ xs: [Int]) -> Int {
    return xs[xs.count - 1] // want
}

// rattle: (sum: Money, xs: [Money]) -> int
func mean(_ sum: Int, _ xs: [Int]) -> Int {
    return sum / xs.count // want
}
