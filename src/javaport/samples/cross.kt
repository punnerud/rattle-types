// Cross-check samples in Kotlin: the same functions as cross.py and Cross.java. See cross.py.
fun sum_items(xs: IntArray): Long { var s = 0L; for (x in xs) s += x; return s }
fun sum_indexed(xs: IntArray): Long { var s = 0L; for (i in 0 until xs.size) s += xs[i]; return s }
fun index_of_max(xs: IntArray): Int {
    var best = 0
    for (i in 1 until xs.size) if (xs[i] > xs[best]) best = i
    return best
}
fun clamp(x: Int, lo: Int, hi: Int): Int { if (x < lo) return lo; if (x > hi) return hi; return x }
fun linear_search(xs: IntArray, t: Int): Int {
    for (i in xs.indices) if (xs[i] == t) return i
    return -1
}
fun gcd(a0: Int, b0: Int): Int { var a = a0; var b = b0; while (b != 0) { val t = a.mod(b); a = b; b = t }; return a }
fun count_positive(xs: IntArray): Int { var c = 0; for (x in xs) if (x > 0) c += 1; return c }
fun reverse_in_place(xs: IntArray): Int {
    var i = 0
    var j = xs.size - 1
    while (i < j) { val t = xs[i]; xs[i] = xs[j]; xs[j] = t; i += 1; j -= 1 }
    return xs.size
}
fun is_sorted(xs: IntArray): Boolean { for (i in 1 until xs.size) if (xs[i - 1] > xs[i]) return false; return true }
fun dot(xs: IntArray, ys: IntArray): Long { var s = 0L; for (i in 0 until xs.size) s += xs[i].toLong() * ys[i]; return s }
fun fib(n: Int): Long { var a = 0L; var b = 1L; for (i in 0 until n) { val t = a + b; a = b; b = t }; return a }
fun power_of_two(n: Int): Boolean = n > 0 && (n and (n - 1)) == 0
fun abs_diff(a: Int, b: Int): Int = if (a > b) a - b else b - a
fun digit_sum(n0: Int): Int { var n = n0; var s = 0; while (n > 0) { s += n % 10; n /= 10 }; return s }
fun max3(a: Int, b: Int, c: Int): Int = maxOf(a, maxOf(b, c))
fun lower_bound(xs: IntArray, t: Int): Int {
    var lo = 0
    var hi = xs.size
    while (lo < hi) { val mid = (lo + hi).floorDiv(2); if (xs[mid] < t) lo = mid + 1 else hi = mid }
    return lo
}
fun contains(xs: IntArray, t: Int): Boolean { for (x in xs) if (x == t) return true; return false }
fun sign(x: Int): Int { if (x > 0) return 1; if (x < 0) return -1; return 0 }
fun sum_range(lo: Int, hi: Int): Long { var s = 0L; for (i in lo until hi) s += i; return s }
fun xor_all(xs: IntArray): Int { var x = 0; for (v in xs) x = x xor v; return x }
fun d_divide(a: Int, b: Int): Int = a / b
fun d_remainder(a: Int, b: Int): Int = a % b
fun d_multiply(a: Int, b: Int): Int = a * b
fun d_shift(n: Int): Int = 1 shl n
fun d_last(xs: IntArray, i: Int): Int = xs[i]
