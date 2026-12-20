def lower_bound(xs: list[int], x: int) -> int:
    """The first place where x could stand in the sorted list xs."""
    lo = 0
    hi = len(xs)
    while lo < hi:
        mid = (lo + hi) // 2
        if xs[mid] < x:
            lo = mid + 1
        else:
            hi = mid
    return lo


def find(xs: list[int], x: int) -> int:
    """The first index of x, or -1."""
    i = lower_bound(xs, x)
    return i if i < len(xs) and xs[i] == x else -1
