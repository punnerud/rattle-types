"""Values of a type that the checker does not know: they may be kept and given on, and nothing else. Every function with `# want` must
have an error, and no other may. cli/tests_python_types.py checks that."""
from typing import Any, Callable, Iterable, TypeVar
import decimal
import lib
from other import Thing as Q, trusted
T1 = TypeVar("T1")
class K:
    a: int = 0
# rattle:safe
def ok1(r: K, x: Any, y: decimal.Decimal, z: lib.Foo, c: Callable[[int], int]) -> Any:
    v = x if r is not None else y
    return [v, z, c, 1]
# rattle:safe
def ok2(x: Any) -> int:
    if isinstance(x, int) and x != 0:
        return 100 // x
    if isinstance(x, (int, float)):
        return 1
    return len(x) if isinstance(x, str) else 0
# rattle:safe
def ok3(x: Any, k: K | None, d: dict[str, Any]) -> dict[str, Any]:
    if k is None:
        return {"a": 1, "b": "x", "c": [1, 2]}
    y = d.get("q")
    return {"k": k, "x": keep(x), "y": y, "n": len(d)}
# rattle:trust it only stores the value
def keep(x: Any) -> Any:
    return x.y
# rattle:safe
def ok4(xs: list[Any], n: int) -> Any:
    return xs[n] if 0 <= n < len(xs) else None
# rattle:safe
def b1(x: Any) -> Any: return x.y  # want
# rattle:safe
def b2(x: Any) -> bool: return x == 1  # want
# rattle:safe
def b3(x: Any) -> int: return 1 if x else 0  # want
# rattle:safe
def b4(x: Any) -> int: return x  # want
# rattle:safe
def b5(x: Any) -> str: return f"{x}"  # want
# rattle:safe
def b6(x: Any) -> str: return str(x)  # want
# rattle:safe
def b7(x: Any) -> Any: return x()  # want
# rattle:safe
def b8(x: Any, xs: list[Any]) -> bool: return x in xs  # want
# rattle:safe
def b9(x: Any) -> Any: return {x: 1}  # want
# rattle:safe
def b10(x: Any, d: dict[Any, int]) -> Any: return d.get(1)  # want
# rattle:safe
def b11(x: Any) -> Any: return x[0]  # want
# rattle:safe
def b12(x: Iterable[int]) -> int:
    for y in x: return y  # want
    return 0
# rattle:safe
def b13(x: list[Any], y: list[Any]) -> bool: return x == y  # want
# rattle:safe
def b14(x: Any, xs: list[int]) -> int:
    if len(xs) > 0:
        keep(x)
        return xs[0]  # want
    return 0
# rattle:safe
def b15(xs: list[int]) -> int:
    z: Any = xs
    if len(xs) > 0:
        keep(z)
        return xs[0]  # want
    return 0
# rattle:safe
def b16(d: dict[str, int], x: Any) -> int:
    for k in d:
        keep(x)  # want
    return 0
# rattle:safe
def b17(x: Any) -> int:
    if isinstance(x, int) and x != 0:
        x = keep(x)
        return 100 // x  # want
    return 0
# rattle:safe
def b18(x: Any) -> int:
    if isinstance(x, int):
        return 100 // x  # want
    return 0
# rattle:safe
def b19(x: Undefined) -> int: return 0  # want
# rattle:safe
def b20(xs: list[int]) -> list[Any]: return xs  # want
# rattle:safe
def b21(x: Any) -> int:
    if isinstance(x, list): return len(x)  # want
    return 0
# rattle:safe
def b22(x: K) -> int: return x.a  # want
# rattle:safe
def b23(x: Any) -> int: return max(x, 1)  # want
# rattle:safe
def b24(x: Any) -> bool: return not x  # want
# rattle:safe
def b25(x: Any) -> Any: return x or 1  # want
# rattle:safe
def b26(x: Any) -> int: assert x; return 1  # want
# rattle:safe
def b27(d: dict[str, Any]) -> Any: return d["a"]  # want
# rattle:safe
def b28(x: Any) -> list[int]: return [x]  # want
# rattle:safe
def b29(x: Any) -> int:
    while x: pass  # want
    return 1
# rattle:safe
def b30(a: Any, b: Any) -> Any: return a + b  # want
# rattle:safe
def b31(xs: list[Any]) -> list[Any]: return sorted(xs)  # want
