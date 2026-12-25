"""The fixed sample of the tool's self-test. DO NOT EDIT: the hashes of these functions are pinned in
expected.json, and every platform must compute the same ones. `python3 -I cli/build.py --repin` writes a new pin."""
WIDTH = 8
LIMIT = 100


def half(n: int) -> int:
    return n // 2


def ratio(a: int, b: int) -> int:
    return a // b


def first(xs: list):
    return xs[0]


def scale(x: int) -> int:
    return x // WIDTH


def shift(n: int, k: int) -> int:
    return n << k


def guarded(xs: list, i: int):
    if 0 <= i < len(xs):
        return xs[i]
    return None


def mean(xs):
    return sum(xs) / len(xs)


def lookup(table, key):
    return table[key]


def label(n):
    return "grøn %d" % n


class Ring:
    def __init__(self, size: int):
        self.size = size
        self.items = [0] * size

    def at(self, i: int):
        return self.items[i % self.size]


def outer(xs):
    def inner(i):
        return xs[i]
    return inner(0)


def total(xs: list) -> int:
    s = 0
    for i in range(len(xs)):
        s += xs[i]
    return s
