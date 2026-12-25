def total(xs: list[int]) -> int:
    s = 0
    for x in xs:  # no accumulator can overflow: Python's ints have no bound
        s += x
    return s
