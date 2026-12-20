"""Integer arithmetic where Python differs from most languages."""


def gcd(a: int, b: int) -> int:
    while b:
        r = a % b       # takes the sign of b
        a = b
        b = r
    return abs(a)


def isqrt(n: int) -> int:
    """The integer square root, by Newton's method."""
    if n < 0:
        raise ValueError("negative")
    if n == 0:
        return 0
    x = n
    while True:
        y = (x + n // x) // 2
        if y >= x:
            break
        x = y
    return x


def mod_pow(base: int, exp: int, mod: int) -> int:
    if exp < 0: raise ValueError("negative exponent")
    result = 1 % mod                # mod == 0: ZeroDivisionError
    base %= mod
    while exp > 0:
        if exp & 1:
            result = result * base % mod
        base = base * base % mod; exp >>= 1
    return result


def round_half_even(a: int, b: int) -> int:
    """a / b to the nearest integer, ties to even."""
    q = a // b
    r = a - q * b
    twice = 2 * abs(r) - abs(b)
    return q + 1 if twice > 0 or (twice == 0 and q % 2 != 0) else q
