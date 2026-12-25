"""A parallel corpus for the cross-language measurement (index/xlang.py): small algorithms, each written once as an
abstract description and printed in Python, Java, Kotlin, Go and C.

Nothing is downloaded and no model writes the code: `algorithms()` builds a few hundred descriptions from families
(folds over a list, searches, neighbours, two lists, counting loops, digits, scalars, in place, binary search, floor
division), each with its own input domains. Two algorithms never have the same outputs on their inputs: one of two
that do is dropped, so "the other one came first" is always a wrong answer.

So that the measurement is not a tautology, a description is VARIED before it is printed (`vary`), with a draw of
its own per language: other local names; `x += e` or `x = x + e`; a counting loop as `for` or as `while`; a loop over
the items or over their indexes; `a < b` or `b > a`; the leading declarations in another order; a helper local for
`xs[i]`. The plain setting varies nothing: every language prints the same description with the same names.

Near misses are mutants of a description that look alike and differ in meaning: `<` against `<=`, a loop bound or a
start value moved by one, and division that rounds down against division that truncates. A mutant is kept only if
its outputs differ from its base on the inputs.

What a language cannot say is left out, by name: Go and C have no floor division (`fdiv`, `fmod`: Python, Java and
Kotlin only); Python has no truncating division (`tdiv`, `tmod`: Java, Kotlin, Go, C only). `div` and `mod` are
division of what the inputs keep non-negative or compare with zero only, where both roundings agree: Python writes
`//` and `%`, the others `/` and `%`. Their trees differ in the operator, and must: on other inputs the functions do.
"""
import dataclasses
import random

LANGS = ("python", "java", "kotlin", "go", "c")
LISTS = ("xs", "ys")
NAMES = ("a b c d e g h k m p q r s t u w acc total res cur best cnt pos idx lo hi mid left right tmp prev nxt num "
         "key lim step base top bot amt tot agg i j x y z v n").split()
LIST_NAMES = "xs ys arr data items nums vals seq buf vec".split()
C_LEN = ("n_items", "size", "count", "length")


@dataclasses.dataclass
class Alg:
    key: str                    # the function's name in every language
    family: str
    params: list                # [(name, "int" | "ints")]
    ret: str                    # int | bool
    body: list
    doms: tuple                 # the input domain of each parameter
    same_len: bool = False      # two lists of one length
    near: str = None            # the key of the algorithm that this is a near miss of
    mutation: str = None
    inputs: list = None
    outputs: list = None


# ---------------------------------------------------------------- the description language

def c(n): return ("c", n)
def v(x): return ("v", x)
def b(op, l, r): return ("bin", op, l, r)            # + - * & | ^ div mod fdiv fmod tdiv tmod
def cmp(op, l, r): return ("cmp", op, l, r)          # < <= > >= == !=
def at(xs, i): return ("at", xs, i)
def ln(xs): return ("len", xs)
def let(x, e, ty="int"): return ("let", x, ty, e)
def ret(e): return ("ret", e)
TRUE, FALSE = ("bool", True), ("bool", False)
FLIP = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}
STRICT = {"<": "<=", "<=": "<", ">": ">=", ">=": ">"}
NEG = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}


def is_stmts(x):
    return isinstance(x, list)


def walk(x):
    """Every tuple node of a description, statements and expressions."""
    if isinstance(x, list):
        for y in x:
            yield from walk(y)
    elif isinstance(x, tuple) and x and isinstance(x[0], str):
        yield x
        for y in x[1:]:
            if isinstance(y, (list, tuple)):
                yield from walk(y)


def rebuild(x, fn):
    """A copy with fn applied to every tuple node, children first. fn of a statement may return a list."""
    if isinstance(x, list):
        out = []
        for y in x:
            r = rebuild(y, fn)
            out += r if isinstance(r, list) else [r]
        return out
    if isinstance(x, tuple) and x and isinstance(x[0], str):
        return fn(tuple(rebuild(y, fn) if isinstance(y, (list, tuple)) else y for y in x))
    return x


def ops(alg):
    return {n[1] for n in walk(alg.body) if n[0] == "bin"}


def languages(alg):
    """The languages that can say this algorithm."""
    o = ops(alg)
    out = set(LANGS)
    if o & {"fdiv", "fmod"}:
        out -= {"go", "c"}
    if o & {"tdiv", "tmod"}:
        out -= {"python"}
    return out


def divides(alg):
    return bool(ops(alg) & {"div", "mod", "fdiv", "fmod", "tdiv", "tmod"})


def stored(body):
    return {n[1] for n in walk(body) if n[0] in ("let", "set", "aug", "for", "each")}


def rename(x, mp):
    def fn(n):
        t = n[0]
        if t in ("v", "len"):
            return (t, mp.get(n[1], n[1]))
        if t in ("at", "let", "set", "aug", "put", "for", "each"):
            n = (t, mp.get(n[1], n[1]), *n[2:])
            if t == "each":
                n = (t, n[1], mp.get(n[2], n[2]), n[3])
        return n
    return rebuild(x, fn)


def subst(x, name, e):
    return rebuild(x, lambda n: e if n == ("v", name) else n)


# ---------------------------------------------------------------- the families

def guards(X, t=True):
    out = [("pos", cmp(">", X, c(0))), ("neg", cmp("<", X, c(0))), ("nz", cmp("!=", X, c(0))), ("ge3", cmp(">=", X, c(3))),
           ("le5", cmp("<=", X, c(5))), ("even", cmp("==", b("mod", X, c(2)), c(0))), ("m3", cmp("==", b("mod", X, c(3)), c(0)))]
    if t:
        out += [("eqt", cmp("==", X, v("t"))), ("gtt", cmp(">", X, v("t"))), ("let", cmp("<=", X, v("t")))]
    return out


def uses(e, name):
    return any(n == ("v", name) for n in walk(e))


def fold_family(r):
    X = v("x")
    fx = [("id", X), ("sq", b("*", X, X)), ("x2", b("*", X, c(2))), ("p1", b("+", X, c(1))), ("and7", b("&", X, c(7))), ("rsub", b("-", c(10), X))]
    upd = [("sum", 0, lambda F: ("aug", "s", "+", F)), ("xor", 0, lambda F: ("aug", "s", "^", F)), ("or", 0, lambda F: ("aug", "s", "|", F)),
           ("max", -1000, lambda F: ("set", "s", ("max", v("s"), F))), ("min", 1000, lambda F: ("set", "s", ("min", v("s"), F))),
           ("cnt", 0, lambda F: ("aug", "s", "+", c(1))), ("last", 0, lambda F: ("set", "s", F)), ("sub", 0, lambda F: ("aug", "s", "-", F))]
    combos = []
    for un, init, u in upd:
        for fname, F in fx:
            for gname, g in [("all", None)] + guards(X):
                if un == "cnt" and (fname != "id" or g is None):
                    continue
                combos.append((un, init, u, fname, F, gname, g))
    for un, init, u, fname, F, gname, g in r.sample(combos, 96):
        st = u(F)
        t = g is not None and uses(g, "t")
        yield Alg("", "fold", [("xs", "ints")] + ([("t", "int")] if t else []), "int",
                  [let("s", c(init)), ("each", "x", "xs", [("if", g, [st], [])] if g else [st]), ret(v("s"))],
                  ("list",) + (("int",) if t else ()))
    yield Alg("", "fold", [("xs", "ints")], "int", [let("s", c(1)), ("each", "x", "xs", [("aug", "s", "*", v("x"))]), ret(v("s"))], ("lists",))
    yield Alg("", "fold", [("xs", "ints")], "int", [let("s", c(1)), ("each", "x", "xs", [("if", cmp("!=", v("x"), c(0)), [("aug", "s", "*", v("x"))], [])]), ret(v("s"))], ("lists",))


def search_family(r):
    X, i = at("xs", v("i")), v("i")
    preds = guards(X) + [("eqi", cmp("==", X, i)), ("gti", cmp(">", X, i))]
    loop = lambda body: ("for", "i", c(0), ln("xs"), body)
    combos = [(k, p) for k in ("first", "last", "any", "all", "isum") for p in preds]
    for kind, (pn, p) in r.sample(combos, 48):
        t = uses(p, "t")
        params, doms = [("xs", "ints")] + ([("t", "int")] if t else []), ("list",) + (("int",) if t else ())
        if kind == "first":
            body, rt = [loop([("if", p, [ret(i)], [])]), ret(c(-1))], "int"
        elif kind == "last":
            body, rt = [let("r", c(-1)), loop([("if", p, [("set", "r", i)], [])]), ret(v("r"))], "int"
        elif kind == "any":
            body, rt = [loop([("if", p, [ret(TRUE)], [])]), ret(FALSE)], "bool"
        elif kind == "all":
            body, rt = [loop([("if", ("not", p), [ret(FALSE)], [])]), ret(TRUE)], "bool"
        else:
            body, rt = [let("r", c(0)), loop([("if", p, [("aug", "r", "+", i)], [])]), ret(v("r"))], "int"
        yield Alg("", "search", params, rt, body, doms)


def neighbour_family(r):
    L, R, i = at("xs", b("-", v("i"), c(1))), at("xs", v("i")), v("i")
    loop = lambda body: ("for", "i", c(1), ln("xs"), body)
    for op in ("<", "<=", ">", ">=", "==", "!="):
        rel = cmp(op, L, R)
        yield Alg("", "neighbours", [("xs", "ints")], "bool", [loop([("if", rel, [ret(FALSE)], [])]), ret(TRUE)], ("list",))
        yield Alg("", "neighbours", [("xs", "ints")], "int", [let("k", c(0)), loop([("if", rel, [("aug", "k", "+", c(1))], [])]), ret(v("k"))], ("list",))
        yield Alg("", "neighbours", [("xs", "ints")], "int", [loop([("if", rel, [ret(i)], [])]), ret(c(-1))], ("list",))
    yield Alg("", "neighbours", [("xs", "ints")], "int", [let("m", c(0)), loop([("set", "m", ("max", v("m"), b("-", R, L)))]), ret(v("m"))], ("list",))
    yield Alg("", "neighbours", [("xs", "ints")], "int",
              [let("m", c(0)), loop([("if", cmp(">", R, L), [("aug", "m", "+", b("-", R, L))], [("aug", "m", "+", b("-", L, R))])]), ret(v("m"))], ("list",))


def pair_family(r):
    X, Y, i = at("xs", v("i")), at("ys", v("i")), v("i")
    loop = lambda body: ("for", "i", c(0), ln("xs"), body)
    P = [("xs", "ints"), ("ys", "ints")]
    mk = lambda rt, body: Alg("", "pair", list(P), rt, body, ("list", "list"), same_len=True)
    acc = lambda e, op="+": mk("int", [let("s", c(0)), loop([("aug", "s", op, e)]), ret(v("s"))])
    yield acc(b("*", X, Y))
    yield acc(b("-", X, Y))
    yield acc(("min", X, Y))
    yield acc(("max", X, Y))
    yield acc(b("^", X, Y), "^")
    yield mk("int", [let("s", c(-1000)), loop([("set", "s", ("max", v("s"), b("+", X, Y)))]), ret(v("s"))])
    yield mk("int", [let("s", c(0)), loop([("if", cmp(">", X, Y), [("aug", "s", "+", b("-", X, Y))], [("aug", "s", "+", b("-", Y, X))])]), ret(v("s"))])
    for op in ("<", "<=", "==", "!=", ">", ">="):
        yield mk("int", [let("k", c(0)), loop([("if", cmp(op, X, Y), [("aug", "k", "+", c(1))], [])]), ret(v("k"))])
        yield mk("int", [loop([("if", cmp(op, X, Y), [ret(i)], [])]), ret(c(-1))])


def loop_family(r):
    i, n = v("i"), v("n")
    one = lambda body, dom, params=None, rt="int": Alg("", "loop", params or [("n", "int")], rt, body, dom)
    for F in (i, b("*", i, i), b("*", i, c(3)), b("+", i, c(2)), b("&", i, c(1))):
        yield one([let("s", c(0)), ("for", "i", c(0), n, [("aug", "s", "+", F)]), ret(v("s"))], ("nat",))
    for F in (i, b("*", i, i)):
        yield one([let("s", c(0)), ("for", "i", v("lo"), v("hi"), [("aug", "s", "+", F)]), ret(v("s"))], ("int", "int"), [("lo", "int"), ("hi", "int")])
    for k in (2, 3, 5):
        yield one([let("k", c(0)), ("for", "i", c(1), n, [("if", cmp("==", b("mod", i, c(k)), c(0)), [("aug", "k", "+", c(1))], [])]), ret(v("k"))], ("nat",))
    yield one([let("r", c(1)), ("for", "i", c(1), b("+", n, c(1)), [("aug", "r", "*", i)]), ret(v("r"))], ("n10",))
    yield one([let("r", c(1)), ("for", "i", c(0), v("e"), [("aug", "r", "*", v("a"))]), ret(v("r"))], ("small", "exp"), [("a", "int"), ("e", "int")])
    for a0, b0 in ((0, 1), (2, 1), (1, 1)):
        for step in (b("+", v("a"), v("b")), b("+", v("a"), b("*", v("b"), c(2))), b("+", b("-", v("b"), v("a")), c(1))):
            yield one([let("a", c(a0)), let("b", c(b0)), ("for", "i", c(0), n, [let("t", step), ("set", "a", v("b")), ("set", "b", v("t"))]), ret(v("a"))], ("n15",))
    d = v("d")
    yield one([let("k", c(0)), ("for", "d", c(1), b("+", n, c(1)), [("if", cmp("==", b("mod", n, d), c(0)), [("aug", "k", "+", c(1))], [])]), ret(v("k"))], ("pos",))
    yield one([let("k", c(0)), ("for", "d", c(1), b("+", n, c(1)), [("if", cmp("==", b("mod", n, d), c(0)), [("aug", "k", "+", d)], [])]), ret(v("k"))], ("pos",))
    yield one([("if", cmp("<", n, c(2)), [ret(FALSE)], []), let("d", c(2)),
               ("while", cmp("<=", b("*", d, d), n), [("if", cmp("==", b("mod", n, d), c(0)), [ret(FALSE)], []), ("aug", "d", "+", c(1))]), ret(TRUE)], ("nat",), rt="bool")
    for B in (10, 2, 7):
        gt = cmp(">", n, c(0))
        yield one([let("s", c(0)), ("while", gt, [("aug", "s", "+", b("mod", n, c(B))), ("set", "n", b("div", n, c(B)))]), ret(v("s"))], ("dig",))
        yield one([let("s", c(0)), ("while", gt, [("aug", "s", "+", c(1)), ("set", "n", b("div", n, c(B)))]), ret(v("s"))], ("dig",))
        yield one([let("s", c(0)), ("while", gt, [("set", "s", b("+", b("*", v("s"), c(B)), b("mod", n, c(B)))), ("set", "n", b("div", n, c(B)))]), ret(v("s"))], ("dig",))
        yield one([let("s", c(0)), ("while", gt, [("set", "s", ("max", v("s"), b("mod", n, c(B)))), ("set", "n", b("div", n, c(B)))]), ret(v("s"))], ("dig",))
        yield one([let("k", c(0)), ("while", cmp(">=", n, c(B)), [("set", "n", b("div", n, c(B))), ("aug", "k", "+", c(1))]), ret(v("k"))], ("dig",))
    A, Bv = v("a"), v("b")
    yield one([("while", cmp("!=", Bv, c(0)), [let("t", b("mod", A, Bv)), ("set", "a", Bv), ("set", "b", v("t"))]), ret(A)], ("nat", "nat"), [("a", "int"), ("b", "int")])
    yield one([("while", cmp("!=", A, Bv), [("if", cmp(">", A, Bv), [("aug", "a", "-", Bv)], [("aug", "b", "-", A)])]), ret(A)], ("pos", "pos"), [("a", "int"), ("b", "int")])
    yield one([let("s", c(0)), ("while", ("and", cmp("!=", n, c(1)), cmp("<", v("s"), c(50))),
                                [("if", cmp("==", b("mod", n, c(2)), c(0)), [("set", "n", b("div", n, c(2)))], [("set", "n", b("+", b("*", n, c(3)), c(1)))]), ("aug", "s", "+", c(1))]), ret(v("s"))], ("pos",))
    yield one([let("r", c(0)), ("while", cmp("<=", b("*", b("+", v("r"), c(1)), b("+", v("r"), c(1))), n), [("aug", "r", "+", c(1))]), ret(v("r"))], ("dig",))
    yield one([let("k", c(0)), ("while", cmp(">", n, c(0)), [("aug", "k", "+", b("&", n, c(1))), ("set", "n", b("div", n, c(2)))]), ret(v("k"))], ("dig",))
    yield one([let("k", c(0)), ("while", cmp("==", b("&", n, c(1)), c(0)), [("set", "n", b("div", n, c(2))), ("aug", "k", "+", c(1))]), ret(v("k"))], ("pos",))
    yield one([ret(("and", cmp(">", n, c(0)), cmp("==", b("&", n, b("-", n, c(1))), c(0))))], ("int",), rt="bool")


def scalar_family(r):
    A, B, Cc = v("a"), v("b"), v("c")
    P2, P3 = [("a", "int"), ("b", "int")], [("a", "int"), ("b", "int"), ("c", "int")]
    one = lambda params, body, rt="int": Alg("", "scalar", list(params), rt, body, ("int",) * len(params))
    yield one(P3, [("if", cmp("<", A, B), [ret(B)], []), ("if", cmp(">", A, Cc), [ret(Cc)], []), ret(A)])
    yield one([("a", "int")], [("if", cmp(">", A, c(0)), [ret(c(1))], []), ("if", cmp("<", A, c(0)), [ret(c(-1))], []), ret(c(0))])
    yield one(P3, [ret(("max", A, ("max", B, Cc)))])
    yield one(P3, [ret(("min", A, ("min", B, Cc)))])
    yield one(P3, [let("m", A), ("if", cmp(">", B, v("m")), [("set", "m", B)], []), ("if", cmp(">", Cc, v("m")), [("set", "m", Cc)], []), ret(v("m"))])
    yield one([("a", "int")], [("if", cmp("<", A, c(0)), [ret(b("-", c(0), A))], []), ret(A)])
    yield one(P2, [ret(("tern", cmp(">", A, B), b("-", A, B), b("-", B, A)))])
    yield one(P3, [ret(("and", cmp("<=", B, A), cmp("<", A, Cc)))], "bool")
    yield one(P3, [ret(("or", cmp("<", A, B), cmp(">", A, Cc)))], "bool")
    yield one(P3, [("if", cmp("<", A, B), [("if", cmp("<", B, Cc), [ret(B)], []), ("if", cmp("<", A, Cc), [ret(Cc)], []), ret(A)], []),
                   ("if", cmp("<", A, Cc), [ret(A)], []), ("if", cmp("<", B, Cc), [ret(Cc)], []), ret(B)])
    pairs = [(b("-", A, B), b("-", B, A)), (A, B), (b("+", A, B), b("-", A, B)), (b("*", A, c(2)), B), (B, b("+", A, c(1))),
             (c(0), b("-", A, B)), (b("*", A, B), b("+", A, B))]
    for op, (e1, e2) in r.sample([(o, p) for o in ("<", "<=", ">", ">=", "==", "!=") for p in pairs], 30):
        yield one(P2, [("if", cmp(op, A, B), [ret(e1)], []), ret(e2)])
    seen = set()
    while len(seen) < 30:
        o1, o2, o3 = (r.choice("+-*&|^") for _ in range(3))
        k = r.choice((1, 2, 3, 5, 7))
        key = (o1, o2, o3, k)
        if key in seen:
            continue
        seen.add(key)
        yield one(P2, [let("t", b(o1, A, B)), let("u", b(o2, v("t"), c(k))), ret(b(o3, v("u"), A))])
    for k1, k2 in ((0, 0), (0, 5), (3, -2), (-1, 1), (5, 5)):
        for (x, y, z) in ((A, B, b("+", A, B)), (b("-", A, B), c(1), c(0)), (b("*", A, c(2)), b("*", B, c(2)), c(-1))):
            yield one(P2, [("if", cmp(">", A, c(k1)), [("if", cmp(">", B, c(k2)), [ret(x)], []), ret(y)], []), ret(z)])


def inplace_family(r):
    i, X, n = v("i"), at("xs", v("i")), ln("xs")
    tail = [let("s", c(0)), ("for", "j", c(0), n, [("set", "s", b("+", b("*", v("s"), c(3)), at("xs", v("j"))))]), ret(v("s"))]
    one = lambda body, dom="list", params=None: Alg("", "inplace", params or [("xs", "ints")], "int", body + tail, (dom,) + (("int",) if params else ()))
    yield one([let("lo", c(0)), let("hi", b("-", n, c(1))),
               ("while", cmp("<", v("lo"), v("hi")), [let("t", at("xs", v("lo"))), ("put", "xs", v("lo"), at("xs", v("hi"))), ("put", "xs", v("hi"), v("t")),
                                                      ("aug", "lo", "+", c(1)), ("aug", "hi", "-", c(1))])])
    yield one([("for", "i", c(1), n, [("put", "xs", i, b("+", X, at("xs", b("-", i, c(1)))))])])
    yield one([("for", "i", c(0), n, [("put", "xs", i, b("+", X, v("t")))])], params=[("xs", "ints"), ("t", "int")])
    yield one([("for", "i", c(0), n, [("put", "xs", i, b("-", c(0), X))])])
    yield one([("for", "i", c(0), n, [("if", cmp("<", X, c(0)), [("put", "xs", i, c(0))], [])])])
    yield one([("for", "i", c(1), n, [("if", cmp(">", at("xs", b("-", i, c(1))), X), [let("t", X), ("put", "xs", i, at("xs", b("-", i, c(1)))), ("put", "xs", b("-", i, c(1)), v("t"))], [])])])
    yield one([("for", "i", c(0), n, [("if", cmp("==", b("mod", X, c(2)), c(0)), [("put", "xs", i, b("*", X, c(2)))], [])])])
    yield one([("for", "i", c(0), n, [("put", "xs", i, b("*", X, X))])])
    yield one([("for", "i", c(0), n, [("if", cmp(">", X, v("t")), [("put", "xs", i, v("t"))], [])])], params=[("xs", "ints"), ("t", "int")])
    yield one([("for", "i", c(1), n, [("put", "xs", i, ("max", X, at("xs", b("-", i, c(1)))))])])


def bisect_family(r):
    lo, hi, mid, t = v("lo"), v("hi"), v("mid"), v("t")
    for op in ("<", "<="):
        head = [let("lo", c(0)), let("hi", ln("xs")),
                ("while", cmp("<", lo, hi), [let("mid", b("div", b("+", lo, hi), c(2))),
                                             ("if", cmp(op, at("xs", mid), t), [("set", "lo", b("+", mid, c(1)))], [("set", "hi", mid)])])]
        yield Alg("", "bisect", [("xs", "ints"), ("t", "int")], "int", head + [ret(lo)], ("sorted", "int"))
    yield Alg("", "bisect", [("xs", "ints"), ("t", "int")], "bool",
              [let("lo", c(0)), let("hi", ln("xs")),
               ("while", cmp("<", lo, hi), [let("mid", b("div", b("+", lo, hi), c(2))),
                                            ("if", cmp("<", at("xs", mid), t), [("set", "lo", b("+", mid, c(1)))], [("set", "hi", mid)])]),
               ret(("and", cmp("<", lo, ln("xs")), cmp("==", at("xs", lo), t)))], ("sorted", "int"))


def floor_family(r):
    """Division on numbers that may be negative, rounding down. Its near misses truncate."""
    A, B = v("a"), v("b")
    out = []
    for k in (2, 3, 10):
        out.append(([("a", "int")], [ret(b("fdiv", A, c(k)))], ("int",)))
        out.append(([("a", "int")], [ret(b("fmod", A, c(k)))], ("int",)))
    out.append(([("a", "int"), ("b", "int")], [ret(b("fdiv", b("+", A, B), c(2)))], ("int", "int")))
    out.append(([("a", "int")], [ret(b("-", A, b("fmod", A, c(4))))], ("int",)))
    out.append(([("a", "int"), ("b", "int")], [ret(b("fdiv", A, B))], ("int", "pos")))
    out.append(([("a", "int"), ("b", "int")], [ret(b("fmod", A, B))], ("int", "pos")))
    out.append(([("a", "int"), ("b", "int")], [let("q", b("fdiv", A, B)), ret(b("+", b("*", v("q"), c(2)), b("fmod", A, B)))], ("int", "pos")))
    out.append(([("xs", "ints")], [let("s", c(0)), ("each", "x", "xs", [("aug", "s", "+", b("fdiv", v("x"), c(2)))]), ret(v("s"))], ("list",)))
    for params, body, doms in out:
        yield Alg("", "floor", params, "int", body, doms)


FAMILIES = (fold_family, search_family, neighbour_family, pair_family, loop_family, scalar_family, inplace_family, bisect_family, floor_family)


# ---------------------------------------------------------------- inputs, and Python as the reference

def one_input(r, dom, length=None):
    lst = lambda lo, hi, a, z: [r.randint(a, z) for _ in range(r.randint(lo, hi) if length is None else length)]
    if dom == "int":
        return r.choice((0, -1, 1, r.randint(-20, 20), r.randint(-20, 20)))
    if dom == "list":
        return lst(0, 6, -20, 20) if r.random() < 0.8 else lst(0, 6, -3, 3)
    if dom == "lists":
        return lst(0, 5, -4, 4)
    if dom == "sorted":
        return sorted(lst(0, 7, -9, 9))
    return r.randint(*{"nat": (0, 40), "pos": (1, 40), "small": (-5, 5), "exp": (0, 8), "n10": (0, 10), "n15": (0, 15), "dig": (0, 9999)}[dom])


def make_inputs(alg, count=36):
    """The same inputs for every algorithm of the same domains, so that their outputs can be compared."""
    r = random.Random(repr((alg.doms, alg.same_len)))
    out = []
    for _ in range(count):
        args, length = [], None
        for d in alg.doms:
            a = one_input(r, d, length if alg.same_len else None)
            if isinstance(a, list) and alg.same_len:
                length = len(a)
            args.append(a)
        out.append(tuple(args))
    return out


STEPS = 20000


class Endless(Exception):
    """A call ran for more lines than any algorithm of the corpus needs."""


def run_python(text, algs):
    """{key: [("ok", value) | ("err", name)]}: our own generated text, run in this process."""
    import sys
    space, left = {}, [0]
    exec(compile(text, "<xcorpus>", "exec"), space)

    def trace(frame, event, arg):                      # a mutant may loop for ever: a budget of lines per call
        left[0] -= 1
        if left[0] < 0:
            raise Endless()
        return trace
    out = {}
    for a in algs:
        res = []
        for args in a.inputs:
            left[0] = STEPS
            sys.settrace(trace)
            try:
                res.append(("ok", space[a.key](*[list(x) if isinstance(x, list) else x for x in args])))
            except Exception as e:
                res.append(("err", type(e).__name__))
            finally:
                sys.settrace(None)
        out[a.key] = res
    return out


def truncating(alg):
    """The same description with truncating division in place of floor division: the reference for what Python
    cannot write is the floor version's text with a helper, never a guess."""
    return dataclasses.replace(alg, body=rebuild(alg.body, lambda n: ("bin", {"fdiv": "tdiv", "fmod": "tmod"}.get(n[1], n[1]), n[2], n[3]) if n[0] == "bin" else n))


def mutants(alg):
    """Near misses of one description, in a fixed order: (mutation, body)."""
    found = []
    nodes = [n for n in walk(alg.body)]
    for n in nodes:
        if n[0] == "cmp" and n[1] in STRICT:
            found.append((f"{n[1]} against {STRICT[n[1]]}", n, ("cmp", STRICT[n[1]], n[2], n[3])))
            break
    for n in nodes:
        if n[0] == "for":
            found.append(("the loop starts one later", n, ("for", n[1], b("+", n[2], c(1)) if n[2][0] != "c" else c(n[2][1] + 1), n[3], n[4])))
            found.append(("the loop ends one earlier", n, ("for", n[1], n[2], b("-", n[3], c(1)), n[4])))
            break
    for n in nodes:
        if n[0] == "let" and n[3][0] == "c":
            found.append(("the start value is one more", n, ("let", n[1], n[2], c(n[3][1] + 1))))
            break
    for what, old, new in found:
        done = []

        def fn(n):
            if n == old and not done:
                done.append(1)
                return new
            return n
        yield what, rebuild(alg.body, fn)


def algorithms(seed=1, near_every=3):
    """(algorithms, counts). Each has its inputs and its outputs in Python (or, without Python, none yet). No two
    with Python have the same outputs on the same inputs."""
    r = random.Random(seed)
    made = [a for fam in FAMILIES for a in fam(r)]
    counts = {"descriptions": len(made)}
    out, seen, texts = [], {}, set()
    plain = Style()

    def reference(a):
        a.inputs = make_inputs(a)
        if "python" in languages(a):
            a.outputs = run_python(Python().function(a, plain), [a])[a.key]
            return repr((a.params, a.doms, a.same_len, a.outputs))
        return None

    def add(a):
        if repr(a.body) in texts:
            counts["dropped: the same description twice"] = counts.get("dropped: the same description twice", 0) + 1
            return False
        a.key = f"f{len(out):03d}" if a.near is None else a.key
        sig = reference(a)
        if sig is not None and any(k == "err" for k, _ in a.outputs):
            if a.near is None:
                raise RuntimeError(f"{a.family} {a.body}: Python raises on its own inputs")
            counts["mutants dropped: raises or never ends"] = counts.get("mutants dropped: raises or never ends", 0) + 1
            return False
        if sig is not None and sig in seen:
            counts["dropped: the same outputs as another one"] = counts.get("dropped: the same outputs as another one", 0) + 1
            return False
        if sig is not None:
            seen[sig] = a.key
        texts.add(repr(a.body))
        out.append(a)
        return True
    for a in made:
        add(a)
    counts["algorithms"] = len(out)
    base = list(out)
    for k, a in enumerate(base):
        if a.family == "floor":
            m = truncating(a)
            m.key, m.near, m.mutation, m.family = a.key + "t", a.key, "truncating against floor division", "near"
            m.inputs, m.outputs = a.inputs, None
            texts.add(repr(m.body))
            out.append(m)
            continue
        if k % near_every:
            continue
        for what, body in mutants(a):
            m = dataclasses.replace(a, body=body, near=a.key, mutation=what, family="near", key=a.key + "m", inputs=None, outputs=None)
            if add(m):
                break
    counts["near misses"] = len(out) - len(base)
    return out, counts


# ---------------------------------------------------------------- variation

class Style:
    """One draw of the variation for one function in one language. Without a generator: nothing varies."""

    def __init__(self, r=None, p=None):
        self.r, self.events = r, []
        self.p = p or {}

    def flip(self, what):
        return self.r is not None and self.r.random() < self.p.get(what, 0)


VARIED = {"names": 1.0, "aug": 0.5, "while": 0.25, "indexed": 0.3, "flip": 0.2, "order": 0.5, "helper": 0.3}
STRUCTURAL = ("while", "indexed", "flip", "order", "helper")


def fresh(alg_names, r, pool=NAMES):
    free = [n for n in pool if n not in alg_names]
    return r.choice(free) if r is not None else free[0]


def vary(alg, style):
    """The description as one language's writer would put it under this draw: (params, body). The events that
    change the structure are recorded in style.events."""
    body, r = alg.body, style.r
    names = {p for p, _ in alg.params} | stored(body)
    if style.flip("indexed"):
        def each(n):
            if n[0] == "each" and n[1] not in {m[1] for m in walk(n[3]) if m[0] in ("set", "aug", "let")}:
                i = fresh(names | {"i_"}, None, ("i_", "j_", "k_"))
                names.add(i)
                style.events.append("indexed")
                return ("for", i, c(0), ln(n[2]), subst(n[3], n[1], at(n[2], v(i))))
            return n
        body = rebuild(body, each)
    if style.flip("helper"):
        def helper(n):
            if n[0] == "for" and n[3][0] == "len" and n[2][0] == "c" and n[2][1] >= 0:
                item = at(n[3][1], v(n[1]))
                puts = any(m[0] == "put" for m in walk(n[4]))
                if not puts and sum(1 for m in walk(n[4]) if m == item) >= 1:
                    t = fresh(names | {"t_"}, None, ("t_", "u_", "w_"))
                    names.add(t)
                    style.events.append("helper")
                    return ("for", n[1], n[2], n[3], [let(t, item)] + rebuild(n[4], lambda m: v(t) if m == item else m))
            return n
        body = rebuild(body, helper)
    if style.flip("while"):
        def loop(n):
            if n[0] == "for" and n[1] not in {m[1] for m in walk(n[4]) if m[0] in ("set", "aug")} and style.r.random() < 0.8:
                style.events.append("while")
                return [let(n[1], n[2]), ("while", cmp("<", v(n[1]), n[3]), n[4] + [("aug", n[1], "+", c(1))])]
            return n
        if not any(n[0] == "for" and any(m[0] == "ret" for m in walk(n[4])) and False for n in walk(body)):
            body = rebuild(body, loop)
    if style.p.get("flip"):
        def flip(n):
            if n[0] == "cmp" and n[1] in STRICT and style.flip("flip"):
                style.events.append("flip")
                return ("cmp", FLIP[n[1]], n[3], n[2])
            return n
        body = rebuild(body, flip)
    if style.flip("order"):
        k = 0
        while k < len(body) and body[k][0] == "let" and body[k][3][0] == "c":
            k += 1
        if k >= 2:
            head = body[:k]
            r.shuffle(head)
            if head != body[:k]:
                style.events.append("order")
            body = head + body[k:]
    if style.p.get("aug") is not None:
        def aug(n):
            if n[0] == "aug" and style.flip("aug"):
                return ("set", n[1], b(n[2], v(n[1]), n[3]))
            if n[0] == "set" and n[2][0] == "bin" and n[2][2] == ("v", n[1]) and n[2][1] in "+-*&|^" and style.flip("aug"):
                return ("aug", n[1], n[2][1], n[2][3])
            return n
        body = rebuild(body, aug)
    params = list(alg.params)
    if style.flip("names"):
        mp, used = {}, set()
        for n in sorted(names):
            pool = LIST_NAMES if n in LISTS else NAMES
            mp[n] = r.choice([x for x in pool if x not in used])
            used.add(mp[n])
        body = rename(body, mp)
        params = [(mp[p], t) for p, t in params]
    return params, body


# ---------------------------------------------------------------- printers

class Printer:
    BIN = {"+": "+", "-": "-", "*": "*", "&": "&", "|": "|", "^": "^", "div": "/", "mod": "%", "tdiv": "/", "tmod": "%"}
    AND, OR, NOT = "&&", "||", "!"
    TRUE, FALSE = "true", "false"
    OPEN, CLOSE, END = " {", "}", ";"

    def function(self, alg, style):
        params, body = vary(alg, style)
        self.params, self.lists = params, [p for p, t in params if t == "ints"]
        self.writes = any(n[0] == "put" for n in walk(body))
        self.used = {p for p, _ in params} | stored(body)
        return self.whole(alg, params, self.prepare(body))

    def prepare(self, body):
        return body

    def e(self, x, top=False):
        t = x[0]
        if t == "c":
            return str(x[1])
        if t == "bool":
            return self.TRUE if x[1] else self.FALSE
        if t == "v":
            return x[1]
        if t == "len":
            return self.length(x[1])
        if t == "at":
            return f"{x[1]}[{self.e(x[2], True)}]"
        if t == "bin":
            s = self.binary(x[1], self.e(x[2]), self.e(x[3]))
        elif t == "cmp":
            s = f"{self.e(x[2])} {x[1]} {self.e(x[3])}"
        elif t == "and":
            s = f"{self.e(x[1])} {self.AND} {self.e(x[2])}"
        elif t == "or":
            s = f"{self.e(x[1])} {self.OR} {self.e(x[2])}"
        elif t == "not":
            return f"{self.NOT}({self.e(x[1], True)})"
        elif t in ("min", "max"):
            return self.minmax(t, self.e(x[1], True), self.e(x[2], True))
        elif t == "tern":
            s = self.ternary(self.e(x[1], True), self.e(x[2]), self.e(x[3]))
        else:
            raise ValueError(x)
        return s if top else f"({s})"

    def binary(self, op, l, r):
        return f"{l} {self.BIN[op]} {r}"

    def block(self, stmts, depth):
        out = []
        for s in stmts:
            out += self.s(s, depth)
        return out

    def braces(self, head, stmts, depth):
        pad = "    " * depth
        return [f"{pad}{head}{self.OPEN}", *self.block(stmts, depth + 1), *([f"{pad}{self.CLOSE}"] if self.CLOSE else [])]

    def s(self, x, depth):
        pad, t = "    " * depth, x[0]
        if t == "let":
            return [pad + self.declare(x[1], x[2], self.e(x[3], True)) + self.END]
        if t == "set":
            return [f"{pad}{x[1]} = {self.e(x[2], True)}{self.END}"]
        if t == "aug":
            return [pad + self.augmented(x[1], x[2], self.e(x[3], True)) + self.END]
        if t == "put":
            return [f"{pad}{x[1]}[{self.e(x[2], True)}] = {self.e(x[3], True)}{self.END}"]
        if t == "ret":
            return [f"{pad}return {self.e(x[1], True)}{self.END}"]
        if t == "if":
            out = self.braces(self.cond("if", self.e(x[1], True)), x[2], depth)
            if x[3]:
                out = self.orelse(out, x[3], depth)
            return out
        if t == "while":
            return self.braces(self.cond(self.WHILE, self.e(x[1], True)), x[2], depth)
        if t == "for":
            return self.braces(self.counting(x[1], self.e(x[2], True), self.e(x[3], True), x[2]), x[4], depth)
        if t == "each":
            return self.braces(self.items(x[1], x[2]), x[3], depth)
        raise ValueError(x)

    WHILE = "while"

    def cond(self, word, c):
        return f"{word} ({c})"

    def orelse(self, out, stmts, depth):
        pad = "    " * depth
        return out[:-1] + [f"{pad}}} else {{", *self.block(stmts, depth + 1), f"{pad}}}"]

    def augmented(self, name, op, e):
        return f"{name} {self.BIN[op]}= {e}"


class Python(Printer):
    BIN = {**Printer.BIN, "div": "//", "mod": "%", "fdiv": "//", "fmod": "%"}
    AND, OR, NOT, TRUE, FALSE = "and", "or", "not ", "True", "False"
    OPEN, CLOSE, END = ":", "", ""

    def whole(self, alg, params, body):
        ty = {"int": "int", "ints": "list[int]", "bool": "bool"}
        head = f"def {alg.key}({', '.join(f'{p}: {ty[t]}' for p, t in params)}) -> {ty[alg.ret]}:"
        return "\n".join([head, *self.block(body, 1)]) + "\n"

    def length(self, xs): return f"len({xs})"
    def minmax(self, t, l, r): return f"{t}({l}, {r})"
    def ternary(self, c, l, r): return f"{l} if {c} else {r}"
    def declare(self, name, ty, e): return f"{name} = {e}"
    def cond(self, word, c): return f"{word} {c}"
    def counting(self, i, lo, hi, lo_node): return f"for {i} in range({hi})" if lo_node == ("c", 0) else f"for {i} in range({lo}, {hi})"
    def items(self, x, xs): return f"for {x} in {xs}"

    def orelse(self, out, stmts, depth):
        return out + ["    " * depth + "else:", *self.block(stmts, depth + 1)]


class Java(Printer):
    TY = {"int": "int", "ints": "int[]", "bool": "boolean"}

    def whole(self, alg, params, body):
        head = f"    static {self.TY[alg.ret]} {alg.key}({', '.join(f'{self.TY[t]} {p}' for p, t in params)}) {{"
        return "\n".join([head, *self.block(body, 2), "    }"]) + "\n"

    def binary(self, op, l, r):
        if op in ("fdiv", "fmod"):
            return f"Math.floor{'Div' if op == 'fdiv' else 'Mod'}({l}, {r})"
        return super().binary(op, l, r)

    def e(self, x, top=False):
        if x[0] == "bin" and x[1] in ("fdiv", "fmod"):
            return self.binary(x[1], self.e(x[2], True), self.e(x[3], True))
        return super().e(x, top)

    def length(self, xs): return f"{xs}.length"
    def minmax(self, t, l, r): return f"Math.{t}({l}, {r})"
    def ternary(self, c, l, r): return f"{c} ? {l} : {r}"
    def declare(self, name, ty, e): return f"{self.TY[ty]} {name} = {e}"
    def counting(self, i, lo, hi, lo_node): return f"for (int {i} = {lo}; {i} < {hi}; {i}++)"
    def items(self, x, xs): return f"for (int {x} : {xs})"


class Kotlin(Printer):
    BIN = {**Printer.BIN, "&": "and", "|": "or", "^": "xor"}
    TY = {"int": "Int", "ints": "IntArray", "bool": "Boolean"}
    END = ""

    def whole(self, alg, params, body):
        again = [p for p, t in params if p in stored(body)]          # a Kotlin parameter cannot be assigned
        head = f"fun {alg.key}({', '.join(f'{p}0: {self.TY[t]}' if p in again else f'{p}: {self.TY[t]}' for p, t in params)}): {self.TY[alg.ret]} {{"
        return "\n".join([head, *[f"    var {p} = {p}0" for p in again], *self.block(body, 1), "}"]) + "\n"

    def e(self, x, top=False):
        if x[0] == "bin" and x[1] in ("fdiv", "fmod"):
            return f"{self.e(x[2])}.{'floorDiv' if x[1] == 'fdiv' else 'mod'}({self.e(x[3], True)})"
        return super().e(x, top)

    def augmented(self, name, op, e):
        return f"{name} {self.BIN[op]}= {e}" if op in "+-*" else f"{name} = {name} {self.BIN[op]} ({e})"

    def length(self, xs): return f"{xs}.size"
    def minmax(self, t, l, r): return f"{t}Of({l}, {r})"
    def ternary(self, c, l, r): return f"if ({c}) {l} else {r}"
    def declare(self, name, ty, e): return f"var {name} = {e}"
    def counting(self, i, lo, hi, lo_node): return f"for ({i} in {lo} until {hi})"
    def items(self, x, xs): return f"for ({x} in {xs})"


class Go(Printer):
    TY = {"int": "int", "ints": "[]int", "bool": "bool"}
    END, WHILE = "", "for"

    def whole(self, alg, params, body):
        head = f"func {alg.key}({', '.join(f'{p} {self.TY[t]}' for p, t in params)}) {self.TY[alg.ret]} {{"
        return "\n".join([head, *self.block(body, 1), "}"]) + "\n"

    def s(self, x, depth):
        pad = "    " * depth
        if x[0] == "ret" and x[1][0] == "tern":                      # Go has no conditional expression
            return [*self.braces(f"if {self.e(x[1][1], True)}", [ret(x[1][2])], depth), f"{pad}return {self.e(x[1][3], True)}"]
        return super().s(x, depth)

    def length(self, xs): return f"len({xs})"
    def minmax(self, t, l, r): return f"{t}({l}, {r})"
    def declare(self, name, ty, e): return f"{name} := {e}"
    def cond(self, word, c): return f"{word} {c}"
    def counting(self, i, lo, hi, lo_node): return f"for {i} := {lo}; {i} < {hi}; {i}++"
    def items(self, x, xs): return f"for _, {x} := range {xs}"


class C(Printer):
    TY = {"int": "int", "bool": "_Bool"}
    TRUE, FALSE = "1", "0"

    def prepare(self, body):
        names = set(self.used)

        def each(n):                                                  # C has no loop over the items
            if n[0] == "each":
                i = fresh(names, None, ("i", "j", "k", "i_", "j_", "k_"))
                names.add(i)
                if n[1] in {m[1] for m in walk(n[3]) if m[0] in ("set", "aug")}:
                    return ("for", i, c(0), ln(n[2]), [let(n[1], at(n[2], v(i)))] + n[3])
                return ("for", i, c(0), ln(n[2]), subst(n[3], n[1], at(n[2], v(i))))
            return n
        return rebuild(body, each)

    def whole(self, alg, params, body):
        self.n = next(n for n in C_LEN if n not in self.used)
        ps = ([f"int {self.n}"] if self.lists else []) + \
             [f"{'' if self.writes else 'const '}int {p}[static {self.n}]" if t == "ints" else f"int {p}" for p, t in params]
        head = f"{self.TY[alg.ret]} {alg.key}({', '.join(ps)}) {{"
        return "\n".join([head, *self.block(body, 1), "}"]) + "\n"

    def signature(self, alg, style):
        """(result type, parameter text) as cport's harness wants them, for the same draw."""
        text = self.function(alg, style).split("\n", 1)[0]
        return self.TY[alg.ret], text[text.index("(") + 1:text.rindex(")")]

    def length(self, xs): return self.n
    def minmax(self, t, l, r): return f"(({l}) {'<' if t == 'min' else '>'} ({r}) ? ({l}) : ({r}))"
    def ternary(self, c, l, r): return f"{c} ? {l} : {r}"
    def declare(self, name, ty, e): return f"{self.TY[ty]} {name} = {e}"
    def counting(self, i, lo, hi, lo_node): return f"for (int {i} = {lo}; {i} < {hi}; {i}++)"


PRINTERS = {"python": Python, "java": Java, "kotlin": Kotlin, "go": Go, "c": C}
FILES = {"python": "x.py", "java": "XJ.java", "kotlin": "XK.kt", "go": "x.go", "c": "x.c"}


def render(algs, lang, setting="plain", draw=0, seed=7):
    """(the text of one source file, {key: structural events}) of every algorithm that the language can say."""
    parts, events = [], {}
    for a in algs:
        if lang not in languages(a):
            continue
        style = Style() if setting == "plain" else Style(random.Random(repr((seed, setting, draw, lang, a.key))), VARIED)
        parts.append(PRINTERS[lang]().function(a, style))
        events[a.key] = tuple(style.events)
    body = "\n".join(parts)
    if lang == "java":
        body = "class XJ {\n" + body + "}\n"
    elif lang == "go":
        body = "package main\n\n" + body
    return body, events
