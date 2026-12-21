"""Cross-check samples: the same functions in Python, Java (Cross.java) and Kotlin (cross.kt).

The first group has the same meaning in all three on the inputs that javaport/crosscheck.py gives them; the second
(names starting with d_) has a deliberately different meaning: floor against truncating division, unbounded against
32-bit integers, masked shifts, and negative indexes.
"""


def sum_items(xs: list[int]) -> int:
    s = 0
    for x in xs:
        s += x
    return s


def sum_indexed(xs: list[int]) -> int:
    s = 0
    for i in range(len(xs)):
        s += xs[i]
    return s


def index_of_max(xs: list[int]) -> int:
    best = 0
    for i in range(1, len(xs)):
        if xs[i] > xs[best]:
            best = i
    return best


def clamp(x: int, lo: int, hi: int) -> int:
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x


def linear_search(xs: list[int], t: int) -> int:
    for i in range(len(xs)):
        if xs[i] == t:
            return i
    return -1


def gcd(a: int, b: int) -> int:
    while b != 0:
        t = a % b
        a = b
        b = t
    return a


def count_positive(xs: list[int]) -> int:
    c = 0
    for x in xs:
        if x > 0:
            c += 1
    return c


def reverse_in_place(xs: list[int]) -> int:
    i = 0
    j = len(xs) - 1
    while i < j:
        t = xs[i]
        xs[i] = xs[j]
        xs[j] = t
        i += 1
        j -= 1
    return len(xs)


def is_sorted(xs: list[int]) -> bool:
    for i in range(1, len(xs)):
        if xs[i - 1] > xs[i]:
            return False
    return True


def dot(xs: list[int], ys: list[int]) -> int:
    s = 0
    for i in range(len(xs)):
        s += xs[i] * ys[i]
    return s


def fib(n: int) -> int:
    a = 0
    b = 1
    for i in range(n):
        t = a + b
        a = b
        b = t
    return a


def power_of_two(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def abs_diff(a: int, b: int) -> int:
    return a - b if a > b else b - a


def digit_sum(n: int) -> int:
    s = 0
    while n > 0:
        s += n % 10
        n //= 10
    return s


def max3(a: int, b: int, c: int) -> int:
    return max(a, max(b, c))


def lower_bound(xs: list[int], t: int) -> int:
    lo = 0
    hi = len(xs)
    while lo < hi:
        mid = (lo + hi) // 2
        if xs[mid] < t:
            lo = mid + 1
        else:
            hi = mid
    return lo


def contains(xs: list[int], t: int) -> bool:
    for x in xs:
        if x == t:
            return True
    return False


def sign(x: int) -> int:
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


def sum_range(lo: int, hi: int) -> int:
    s = 0
    for i in range(lo, hi):
        s += i
    return s


def xor_all(xs: list[int]) -> int:
    x = 0
    for v in xs:
        x ^= v
    return x


def d_divide(a: int, b: int) -> int:
    return a // b


def d_remainder(a: int, b: int) -> int:
    return a % b


def d_multiply(a: int, b: int) -> int:
    return a * b


def d_shift(n: int) -> int:
    return 1 << n


def d_last(xs: list[int], i: int) -> int:
    return xs[i]
