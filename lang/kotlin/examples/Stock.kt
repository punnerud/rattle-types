// rattle: (xs: [Money], i: int) -> int
fun at(xs: IntArray, i: Int): Int {
    if (i < 0 || i >= xs.size) return -1
    return xs[i]
}

// rattle: (xs: [Money]) -> int
fun best(xs: IntArray): Int {
    var most = 0
    for (i in 0 until xs.size) {
        if (xs[i] > most) { most = xs[i] }
    }
    return most
}

// rattle: (xs: [Money]) -> int
fun capped(xs: IntArray): Int {
    var sum = 0
    for (x in xs) {
        if (sum <= 1000000) { sum += x }
    }
    return sum
}

// rattle: (xs: [Money]) -> int
fun last(xs: IntArray): Int {
    return xs[xs.size - 1] // want
}

// rattle: (sum: Money, xs: [Money]) -> int
fun mean(sum: Int, xs: IntArray): Int {
    return sum / xs.size // want
}
