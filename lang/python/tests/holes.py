"""Every function here can raise, gives a value that its type forbids, or does what the checker does not follow. The line with
`want` must have an error (or the line of its `def`), and no other function may have one. cli/tests_python_types.py checks that."""
import functools
import math
from typing import Annotated, Optional, cast

import other
from other import LIMIT, Small, typed
from ..rattle_num import NonZero, Percent, Port, to_non_zero

Bad1 = Annotated[int, "self != x"]  # want
Bad2 = Annotated[str, "self > 0"]  # want
Bad3 = Annotated[int, "n != 0"]  # want
Bad4 = Annotated[int, "self > 0 or self < -5"]  # want
ZERO: NonZero = 0  # want
Many = list[NonZero]  # want
other.LIMIT = 0  # want


def index(xs: list[int], i: int, n: NonZero) -> int: return xs[i] // n  # want
def negative(xs: list[int], n: NonZero) -> int: return xs[-1] // n  # want
def divide(a: int, b: int, n: NonZero) -> int: return a // b + n  # want
def modulo(a: int, b: int, n: NonZero) -> int: return a % b + n  # want
def real(a: int, b: int, n: NonZero) -> float: return a / b + n  # want
def floats(a: float, b: float, n: NonZero) -> float: return a / b + n  # want
def aug(a: int, b: int, n: NonZero) -> int: a //= b; return a + n  # want
def augitem(xs: list[int], i: int, n: NonZero) -> None: xs[i] += n  # want
def augdiv(xs: list[int], b: int, n: NonZero) -> None: xs[0] //= b  # want
def store(xs: list[int], i: int, n: NonZero) -> None: xs[i] = n  # want
def shift(a: int, by: int, n: NonZero) -> int: return a << by  # want
def key(d: dict[str, int], n: NonZero) -> int: return d["a"] // n  # want
def text(s: str, n: NonZero) -> str: return s[n]  # want
def none(n: Optional[NonZero]) -> int: return 10 // n  # want
def nothing(d: dict[str, int], n: NonZero) -> int: return d.get("a") + n  # want
def raises(n: NonZero) -> int: raise ValueError(n)  # want
def asserts(x: int, n: NonZero) -> int: assert x > 0; return x // n  # want
def attribute(x: other.Thing, n: NonZero) -> int: return x.y // n  # want
def wrongtype(s: str, n: NonZero) -> int: return s + n  # want
def number(s: str, n: NonZero) -> int: return int(s) // n  # want
def smallest(xs: list[int], n: NonZero) -> int: return min(xs) // n  # want
def pops(xs: list[int], n: NonZero) -> int: return xs.pop() // n  # want
def removes(xs: list[int], n: NonZero) -> None: xs.remove(n)  # want
def finds(s: str, n: NonZero) -> int: return s.index("a") + n  # want
def splits(s: str, by: str, n: NonZero) -> list[str]: return s.split(by)  # want
def library(n: NonZero) -> int: return math.isqrt(n)  # want
def prints(n: NonZero) -> None: print(n)  # want
def power(a: int, b: int, n: NonZero) -> int: return a ** b  # want
def steps(a: int, n: NonZero) -> int: return sum(range(0, 10, a)) + n  # want
def formats(s: str, n: NonZero) -> str: return s % n  # want
def fstring(n: NonZero) -> str: return f"{n:s}"  # want
def compares(a: str, n: NonZero) -> bool: return a < n  # want
def hashes(xs: list[int], n: NonZero) -> bool: return xs in {(1, 2)}  # want
def callsbare(x: int, n: NonZero) -> int: return other.bare(x) + n
def callsuntyped(n: NonZero) -> int: return other.untyped(n)  # want
def callback(f, n: NonZero) -> int: return f(n)  # want
def unset(x: int, n: NonZero) -> int:  # want
    if x > 0:
        y = 1
    return y // n
def unsetloop(xs: list[int], n: NonZero) -> int:  # want
    for x in xs:
        y = x
    return y // n
def noend(x: int, n: NonZero) -> int:  # want
    if x > 0:
        return n
def loop(xs: list[int], n: NonZero) -> int:
    t = 0
    for i in range(len(xs) + 1):
        t += xs[i]  # want
    return t // n
def shrinks(xs: list[int], n: NonZero) -> int:
    if len(xs) > 3:
        xs.clear()
        return xs[2]  # want
    return n
def alias(xs: list[list[int]], n: NonZero) -> int:
    if len(xs) > 0 and len(xs[0]) > 0:
        ys = xs[0]
        ys.clear()
        return xs[0][0]  # want
    return n
def othershrinks(xs: list[int], n: NonZero) -> int:
    if len(xs) > 0:
        clears(xs)
        return xs[0]  # want
    return n
def clears(xs: list[int]) -> None: xs.clear()
def changes(d: dict[int, int], n: NonZero) -> None:  # want
    for k in d:
        d[k + 1] = n
def changescall(d: dict[int, int], n: NonZero) -> None:  # want
    for k in d:
        grows(d, k)
def grows(d: dict[int, int], k: int) -> None: d[k + 1] = 1
def caught(xs: list[int], n: NonZero) -> int:  # want
    try:
        return xs[0]
    except IndexError:
        return n
def nested(n: NonZero) -> int:  # want
    def inner(x: int) -> int:
        return 1 // x
    return inner(0)
def lambdas(n: NonZero) -> int: f = lambda x: 1 // x; return f(0)  # want
def comp(xs: list[int], n: NonZero) -> list[int]: return [n // x for x in xs]  # want
def gen(xs: list[int], n: NonZero) -> int: return sum(n // x for x in xs)  # want
def andor(a: int, b: int, n: NonZero) -> bool: return a > 0 or 1 // b > 0  # want
def ternary(a: int, b: int, n: NonZero) -> int: return 1 // b if a > 0 else n  # want
def shadow(x: int, n: NonZero) -> int:
    if x != 0:
        x = 0
        return 1 // x  # want
    return n
def rebinds(n: NonZero) -> int:
    n = n - 1  # want
    return 10 // n
def local(x: int) -> int: m: NonZero = x; return 10 // m  # want
def gives(x: int) -> NonZero: return x  # want
def gives2(x: int) -> NonZero: return x if x > 0 else None  # want
def gives3(x: int) -> Percent | None: return x if x <= 100 else None  # want
def widens(p: Percent) -> NonZero: return p  # want
def passes(x: int, n: NonZero) -> int: return typed(x)  # want
def unpack(t: tuple[int, ...], n: NonZero) -> int: a, b = t; return a  # want
def star(*n: NonZero) -> int: return 1  # want
def inside(xs: list[NonZero]) -> int: return 1  # want
def default(n: NonZero = 0) -> int: return 10 // n  # want
def unannotated(x, n: NonZero) -> int: return x  # want
def castit(x: int) -> int: return 10 // cast(NonZero, x)  # want
async def later(n: NonZero) -> int: return n  # want
def yields(n: NonZero): yield n  # want
@functools.cache
def decorated(n: NonZero) -> int: return n  # want
def onlylocal(x: int) -> int:  # it has the type inside only
    m: Optional[NonZero] = to_non_zero(x)
    if m is None:
        return 1 // x  # want
    return 100 // m
def uses(x: int) -> int:
    y = typed(1) + x
    return y
def walrus(n: NonZero) -> int: return (y := n)  # want
def isnt(n: NonZero | None) -> int:  # want
    if n is not None:
        return 1
    return 10 // n


# ---- code without a Rattle type that gives a value to one that has it
def caller1(x): return typed(x)  # want
def caller2(x: int): return typed(x)  # want
def caller3(): return typed(9)  # want
def caller4(x: int): return typed(n=x)  # want
def caller5(xs): return [typed(x) for x in xs]  # want
def caller6(xs): return list(map(typed, xs))  # want
def caller7(*a): return typed(*a)  # want
def caller8(**k): return typed(**k)  # want
def caller9(x): return other.typed(x)  # want
def caller10(x):
    def inner():
        return typed(x)  # want
    return inner
def caller11(): return lambda x: typed(x)  # want
def caller12(x: int):
    if x != 0:
        x = change(x)
        return typed(x)  # want
def change(x): return 0
def caller13(x: int): return typed(x if x == 1 else 0)  # want
def caller14(x: int):
    from other import typed as t  # want
    return t(x)
def caller15(): f = typed; return f(0)  # want
def caller16(xs): return (typed(x) for x in xs)  # want
def caller17(x: int):
    if x > 0:
        return typed(x)  # want


class Shop:
    field: NonZero = 0  # want
    made = typed(0)  # want

    def method(self, n: NonZero) -> int: return 1 // n  # want
    def calls(self, x): return typed(x)  # want


typed(0)  # want
for i in range(3):
    typed(i)  # want
COUNT = 30
typed(COUNT)  # want
if COUNT:
    typed(COUNT)  # want
elif typed(LIMIT):  # want
    pass
else:
    from other import typed as again
    again(0)  # want
with open(WHERE) as f:
    typed(int(f.read()))  # want
if __name__ == "__main__":
    typed(0)  # want
