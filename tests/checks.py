"""The checks. Each takes (r, size), returns a count of what it checked, and raises Failed at the first fault."""
import glob
import json
import os
import re
import zlib
import copy
from dataclasses import replace, fields
import pyport
from pyport import core as C, index as X, layout, front, evaluate
from gen import Programs, reformat, value, integer, EDGES
from corners import CORNERS
from negative import NEGATIVE
import locktests
import looser
import projecttests
import dtests
import ctests

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = {os.path.basename(p): open(p, "rb").read() for p in sorted(glob.glob(HERE + "/../samples/*.py"))}


class Failed(Exception):
    pass


def need(ok, *what):
    if not ok:
        raise Failed(" ".join(str(w) for w in what)[:600])


def forward(src, what=""):
    try:
        return pyport.forward(src)
    except C.Reject as x:
        raise Failed(f"{what}: rejected: {x}") from None


# ---- 1. inverse(fwd(x), rex(x)) = x
def roundtrip(r, size):
    n = 0
    for name, src in SAMPLES.items():
        m, res = forward(src, name)
        text = src.decode()
        need(pyport.inverse(m, res) == text, name, "does not come back")
        res = json.loads(json.dumps(res))                       # the residual is plain data
        need(pyport.inverse(C.from_json(json.loads(json.dumps(C.to_json(m)))), res) == text, name, "not plain data")
        crlf = text.replace("\n", "\r\n")
        m2, res2 = forward(crlf, name + " with CRLF")
        need(m2 == m and pyport.inverse(m2, res2) == crlf, name, "with CRLF")
        n += 2
        for _ in range(size):
            new = reformat(r, m, res, layout.Layout)
            t = pyport.inverse(m, new)
            m3, res3 = forward(t, f"{name} reformatted\n{t}\n")
            need(m3 == m, name, "reformatting changed the core\n", t)
            need(pyport.inverse(m3, res3) == t, name, "reformatted source does not come back\n", t)
            n += 1
    return n


# ---- 2. the residual holds only what the core lacks
def lean(r, size):
    n = 0
    for name, src in SAMPLES.items():
        m, res = forward(src, name)
        names = {w for f in m.funcs for w in re.findall(r"'([a-zA-Z_]\w*)'", repr(f.params) + repr(f.body))} | {f.name for f in m.funcs}
        for key, gap in res.get("gaps", {}).items():
            need(re.fullmatch(r"[ \t\r\n;\\]*", re.sub(r"#[^\n]*", "", gap)), name, key, "has code in a gap", repr(gap))
            n += 1
        for p, st in res.get("style", {}).items():
            need(set(st) <= {"doc", "msg", "p", "n", "b", "aug", "ann", "elif", "tc", "rng", "w"}, name, p, st)
            rest = json.dumps([v for k, v in st.items() if k not in ("doc", "msg")])
            need(not names & set(re.findall(r"\w+", rest)), name, p, "has a name of the program in", rest)
            n += 1
    for a, b in [("return a + 0x10", "return a + 0x99"), ("return a // 3", "return a % 4"), ("return a", "return b")]:
        f = "def f(a: int, b: int) -> int:  # c\n    {}\n".format
        x, y = forward(f(a)), forward(f(b))
        need(x[1] == y[1] and x[0] != y[0], a, b, "should differ in the core alone")
        n += 1
    return n


# ---- 3. the evaluator against CPython
def same(a, b):
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(same, a, b))
    return type(a) is type(b) and a == b


def cpython(fn, args):
    before = copy.deepcopy(args)
    try:
        out = ("ok", fn(*args))
    except (ZeroDivisionError, IndexError, ValueError) as x:
        out = ("err", type(x).__name__)
    need(args == before, fn.__name__, "changed its arguments")
    return out


def load(src):
    env = {}
    exec(compile(src, "<sample>", "exec", dont_inherit=True), env)
    return env


def compare(m, env, fn, args, seen, fuel=300_000):
    got = evaluate.run(m, fn, args, fuel)
    need(got[0] != "fuel", fn, args, "runs out of fuel")
    exp = cpython(env[fn], args)
    need(same(got, exp), f"{fn}{tuple(args)}: CPython {exp}, core {got}")
    seen[exp[0] if exp[0] == "ok" else exp[1]] = seen.get(exp[0] if exp[0] == "ok" else exp[1], 0) + 1


def small(r, lo, hi):
    return r.choice([lo, hi, r.randint(lo, hi)])


def data(r, n=40, few=False):
    return bytes(r.choice([0, 1, 255]) if few else r.randrange(256) for _ in range(r.choice([0, 1, 2, r.randint(0, n)])))


def varint(r):
    n = abs(integer(r))
    b = pyport_varint(n)
    return r.choice([b, b, b[:-1], data(r, 6)]) + data(r, 3)


def pyport_varint(n):
    out = []
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + [n])


DOMAINS = {  # arguments that suit each function, with the bad ones that it should refuse
    "encode": lambda r: [integer(r)],
    "size": lambda r: [varint(r), small(r, -3, 4)],
    "decode": lambda r: [varint(r), r.choice([0, 0, 0, -1, 2])],
    "check_digit": lambda r: [[r.randint(0, 9) if r.random() < .99 else r.randint(-3, 12) for _ in range(r.choice([12] * 6 + [0, 11, 13]))]],
    "valid": lambda r: [[r.randint(0, 9) for _ in range(r.choice([13, 13, 13, 12, 0]))]],
    "crc32": lambda r: [data(r, 24), r.choice([0, 0, r.getrandbits(32), integer(r)])],
    "lower_bound": lambda r: [sorted(value(r, "list[int]")), integer(r)],
    "find": lambda r: (lambda xs: [xs, r.choice(xs + [integer(r)])])(sorted(value(r, "list[int]"))),
    "pack": lambda r: [r.choice([data(r, 40, True), bytes([r.randrange(256)]) * r.choice([254, 255, 256, 600])])],
    "unpack": lambda r: [r.choice([data(r, 20), data(r, 20, True)])],
    "mod_pow": lambda r: [integer(r), r.choice([-1, 0, 1, 5, r.getrandbits(40), r.getrandbits(90)]), integer(r)],
    "zigzag": lambda r: [integer(r), r.choice([0, 1, 8, 32, 64, 300])],
    "insertion_sort": lambda r: [[integer(r) for _ in range(r.randint(0, 14))]],
    "sieve": lambda r: [small(r, -5, 120)],
    "histogram": lambda r: [data(r), small(r, -3, 9)],
}


def samples(r, size):
    n, seen = 0, {}
    for name, src in SAMPLES.items():
        m, _ = forward(src, name)
        env = load(src)
        for f in m.funcs:
            for _ in range(size):
                args = DOMAINS[f.name](r) if f.name in DOMAINS else [value(r, t) for _, t in f.params]
                compare(m, env, f.name, args, seen)
                n += 1
        if name == "crc32.py":                                    # and against an independent answer
            for _ in range(20):
                d = data(r, 60)
                need(evaluate.run(m, "crc32", [d, 0]) == ("ok", zlib.crc32(d)), "crc32 is not zlib's")
                n += 1
    samples.seen = seen
    return n


def corners(r, size):
    n, seen = 0, {}
    for what, src, argss in CORNERS:
        m, res = forward(src, what)
        need(pyport.inverse(m, res) == src, what, "does not come back")
        env = load(src)
        for args in argss:
            try:
                compare(m, env, "f", list(args), seen)
            except Failed as x:
                raise Failed(f"[{what}] {x}") from None
            n += 1
    corners.seen = seen
    return n


# ---- 4. random cores: fwd(inverse(y, {})) = y, and the same behaviour as CPython
def programs(r, size):
    n, seen, ran = 0, {}, 0
    for _ in range(size):
        m = Programs(r).module()
        src = pyport.inverse(m, {})
        m2, res2 = forward(src, f"a random program\n{src}")
        need(m2 == m, "fwd(inverse(y)) is not y\n", src, m, m2)
        need(pyport.inverse(m2, res2) == src, "does not come back\n", src)
        env = load(src)
        for _ in range(4):
            args = [value(r, t) for _, t in m.funcs[1].params]
            try:
                compare(m, env, "f", args, seen)
            except Failed as x:
                raise Failed(f"{x}\n{src}") from None
            ran += 1
        n += 1
    programs.seen = {**seen, "runs": ran}
    return n


# ---- 5. putback: edit the core, get the edited Python
def edit(x, test, f):
    """x with f applied to each node for which test holds. Counts them in edit.n."""
    if isinstance(x, tuple):
        return tuple(edit(y, test, f) for y in x)
    if not hasattr(x, "__dataclass_fields__"):
        return x
    x = type(x)(*[edit(getattr(x, g.name), test, f) for g in fields(x)])
    if test(x):
        edit.n += 1
        return f(x)
    return x


def nth(k, cls):
    seen = [0]

    def test(x):
        if isinstance(x, cls):
            seen[0] += 1
            return seen[0] == k + 1
        return False
    return test


is_int = lambda v: lambda x: isinstance(x, C.Int) and x.n == v
is_bin = lambda op: lambda x: isinstance(x, C.Bin) and x.op == op
EDITS = [  # sample, what to change in the core, how, and the same change made to the Python by hand
    ("crc32.py", is_int(0xEDB88320), lambda x: C.Int(0x82F63B78), lambda s: s.replace("0xEDB88320", "0x82F63B78")),
    ("crc32.py", is_int(0xFFFFFFFF), lambda x: C.Int(0xFFFFFFFFFFF), lambda s: s.replace("0xffff_ffff", "0xfff_ffff_ffff")),
    ("ean13.py", is_int(12), lambda x: C.Int(7), lambda s: s.replace("!= 12", "!= 7").replace("range(12)", "range(7)")),
    ("ean13.py", lambda x: isinstance(x, C.Cond), lambda x: replace(x, b=C.Int(-1)), lambda s: s.replace("else 1)", "else -1)")),
    ("numbers.py", is_bin("floordiv"), lambda x: replace(x, op="floormod"), lambda s: s.replace(" // ", " % ")),
    ("search.py", is_bin("add"), lambda x: replace(x, op="mul"), lambda s: s.replace("(lo + hi) // 2", "lo * hi // 2").replace("mid + 1", "mid * 1")),
    ("rle.py", lambda x: isinstance(x, C.Raise), lambda x: C.Raise("IndexError"), lambda s: s.replace("raise ValueError", "raise IndexError")),
    ("varint.py", is_bin("bitor"), lambda x: replace(x, op="add"), lambda s: s.replace(" | ", " + ").replace("|=", "+=")),
    ("varint.py", lambda x: x == C.Int(7), lambda x: C.Int(6), lambda s: re.sub(r"\b7\b", "6", s)),
    ("lists.py", lambda x: isinstance(x, C.Bytes) and x.b.endswith(b"none"), lambda x: C.Bytes(b"\0'\""), lambda s: s.replace(r'b"\x00none"', r'''b"\x00'\""''')),
    ("lists.py", lambda x: isinstance(x, C.Cmp) and x.ops == ("le", "le"), lambda x: replace(x, ops=("lt", "lt")),
     lambda s: re.sub(r"([abc]) <= ([abc]) <= ([abc])", r"\1 < \2 < \3", s)),
    ("zigzag.py", is_bin("shl"), lambda x: replace(x, op="ashr"), lambda s: s.replace("<<", ">>")),
]


def rename(x, a, b):
    return edit(x, lambda y: getattr(y, "name", None) == a or getattr(y, "var", None) == a,
                lambda y: replace(y, **{("var" if hasattr(y, "var") else "name"): b}))


def edits(r, size):
    n = 0
    for name, test, f, by_hand in EDITS:
        m, res = forward(SAMPLES[name], name)
        edit.n = 0
        y = edit(m, test, f)
        need(edit.n > 0 and y != m, name, "nothing was edited")
        want_text = by_hand(SAMPLES[name].decode())
        try:
            got, exact = pyport.putback(y, res)
        except C.NoFit as x:
            raise Failed(f"{name}: the edit was refused: {x}") from None
        need(got == want_text, name, "edited core gives\n", got)
        need(pyport.fwd(got) == y and exact == (pyport.rex(got) == res), name, "putback laws")
        n += 1
    m, res = forward(SAMPLES["crc32.py"])
    y = rename(m, "crc", "acc")
    y = C.Module((replace(y.funcs[0], params=(("data", "bytes"), ("acc", "int"))),))
    got, exact = pyport.putback(y, res)
    s = SAMPLES["crc32.py"].decode()
    head, sep, tail = s.partition("as zlib.crc32 does.'''")
    exp = re.sub(r"\bcrc\b", "acc", head).replace("from acc", "from crc") + sep + re.sub(r"\bcrc\b", "acc", tail)
    need(got == exp and exact, "renaming gives\n", got)
    n += 1
    # every integer literal of every sample, one at a time, by 1 and by 1000
    tally = {"by hand": len(EDITS), "renamed": 1, "integers exact": 0, "integers respelled": 0, "integers refused": 0}
    for name, src in SAMPLES.items():
        m, res = forward(src, name)
        edit.n = 0
        edit(m, lambda x: isinstance(x, C.Int), lambda x: x)
        for k in range(edit.n):
            for delta in (1, 1000):
                y = edit(m, nth(k, C.Int), lambda x: C.Int(x.n + delta))
                try:
                    got, exact = pyport.putback(y, res)
                except C.NoFit:
                    tally["integers refused"] += 1
                    n += 1
                    continue
                need(pyport.fwd(got) == y, name, "integer", k, "putback law")
                need(len(got.splitlines()) == len(src.splitlines()), name, "integer", k, "changed the layout\n", got)
                tally["integers exact" if exact else "integers respelled"] += 1
                n += 1
    need(tally["integers refused"] <= 12, "too many refused:", tally)
    # edits that must be refused, not bent
    m, res = forward(SAMPLES["varint.py"])
    f = m.funcs[0]
    cut = C.Module((replace(f, body=f.body[:2] + f.body[3:]),) + m.funcs[1:])       # its comment would be lost
    wrong = edit(m, is_bin("ashr"), lambda x: replace(x, op="truncdiv"))             # no Python spelling
    typed = edit(m, lambda x: x == C.Int(0x80), lambda x: C.Bool(True))
    for what, y in (("a dropped comment", cut), ("truncating division", wrong), ("a type error", typed)):
        try:
            pyport.putback(y, res)
        except C.NoFit:
            tally["must be refused"] = tally.get("must be refused", 0) + 1
            n += 1
        else:
            raise Failed(f"{what} was accepted")
    need(sum(tally.values()) == n, "the tally", tally, "does not add up to", n)
    edits.seen = tally
    return n


# ---- 6. what is outside the subset is refused, with a message and a place
def negative(r, size):
    for src, msg, line in NEGATIVE:
        try:
            pyport.forward(src)
        except C.Reject as x:
            need(msg in str(x), repr(src), "has the message", str(x), "not", msg)
            need(x.loc is not None, repr(src), "has no place:", x)
            need(line is None or x.loc[0] == line, repr(src), "is placed at", x)
        else:
            raise Failed(f"accepted: {src!r}")
    return len(NEGATIVE)


# ---- 7. hashes and what to recheck
BASE = '''def low(x: int) -> int:
    # seven bits
    return x & 0x7F


def high(x: int) -> int:
    y = x >> 7
    return y


def both(x: int) -> int:
    return low(x) + high(x)


def top(x: int) -> int:
    return both(x) if x > 0 else top(x + 1)


def alone(x: int) -> int:
    return x
'''
RECHECK = [  # what, the edit, the functions that it marks
    ("nothing", lambda s: s, ""),
    ("a comment", lambda s: s.replace("seven bits", "7 bits"), ""),
    ("layout and spelling", lambda s: s.replace("x & 0x7F", "(x  &  127)").replace("\n\n\n", "\n"), ""),
    ("a docstring", lambda s: s.replace("    y = x", "    'doc'\n    y = x"), ""),
    ("a body: constant", lambda s: s.replace("0x7F", "0x3F"), "low"),
    ("a body: operator", lambda s: s.replace(">>", "<<"), "high"),
    ("a body: a local variable's name", lambda s: s.replace("y", "z"), "high"),
    ("an interface: a parameter's name", lambda s: s.replace("def low(x: int)", "def low(w: int)").replace("x & ", "w & "), "low both"),
    ("an interface: a parameter's type, and its caller", lambda s: s.replace("low(x: int)", "low(x: bool)").replace("x & 0x7F", "int(x)").replace("low(x) +", "low(x > 0) +"), "low both"),
    ("an interface: one more parameter, and its caller", lambda s: s.replace("high(x: int)", "high(x: int, k: int)").replace(">> 7", ">> k").replace("high(x)", "high(x, 7)"), "high both"),
    ("an interface: of a recursive function", lambda s: s.replace("def top(x", "def top(t").replace("both(x) if x > 0 else top(x + 1)", "both(t) if t > 0 else top(t + 1)"), "top"),
    ("a body, seen from two levels up", lambda s: s.replace("low(x) + high(x)", "high(x) + low(x)"), "both"),
    ("another function called", lambda s: s.replace("both(x) if", "low(x) if"), "top"),
    ("the order of the functions", lambda s: "def alone(x: int) -> int:\n    return x\n\n\n" + s[:s.index("def alone")], ""),
    ("a new function", lambda s: s + "\n\ndef more(x: int) -> int: return low(x)\n", "more"),
    ("a function that is gone", lambda s: s[:s.index("\n\ndef alone")], ""),
]


def recheck(r, size):
    old = X.index(forward(BASE)[0])
    need({k: v.calls for k, v in old.items()} ==
         {"low": (), "high": (), "both": ("high", "low"), "top": ("both", "top"), "alone": ()}, "calls", old)
    n = 1
    for what, f, marked in RECHECK:
        new = X.index(forward(f(BASE), what)[0])
        need(X.recheck(old, new) == set(marked.split()), what, "marks", X.recheck(old, new), "not", marked)
        n += 1
    with_contract = X.index(forward(BASE)[0], {"low": "result < 128"})
    need(X.recheck(old, with_contract) == {"low", "both"}, "a contract is part of the interface")
    need(X.recheck(old, old, None, {"translator": "2"}) == set(old), "a new translator rechecks all")
    need(X.recheck(old, old, None, {"language": "another"}) == set(old), "another language rechecks all")
    need(X.recheck(old, old, None, {"language version": "0"}) == set(old), "a new Python rechecks all")
    n += 3
    # any change to the core changes a hash: each integer, operator and name of the samples
    for name, src in SAMPLES.items():
        m, _ = forward(src, name)
        idx = X.index(m)
        need(C.from_json(json.loads(X.canonical(m))) == m, name, "the serialization reads back differently")
        for k in range(10 ** 6):
            edit.n = 0
            y = edit(m, nth(k, (C.Int, C.Bin, C.Var, C.Cmp)), lambda x:
                     C.Int(x.n + 1) if isinstance(x, C.Int) else C.Var(x.name + "_") if isinstance(x, C.Var) else
                     replace(x, op=x.op + "_") if isinstance(x, C.Bin) else replace(x, ops=("ne2",) + x.ops[1:]))
            if not edit.n:
                break
            new = X.index(y)
            need(sum(new[f].body != idx[f].body for f in idx) == 1 and
                 all(new[f].interface == idx[f].interface for f in idx), name, "edit", k, "is not seen by one body hash")
            n += 1
    for _ in range(size):
        text = pyport.inverse(m, reformat(r, m, forward(src)[1], layout.Layout))
        need(X.index(forward(text)[0]) == idx, "reformatting changed a hash\n", text)
        n += 1
    return n


CHECKS = {"roundtrip": (roundtrip, 40), "residual is lean": (lean, 0), "samples": (samples, 250),
          "corners": (corners, 0), "random programs": (programs, 1500), "core edits": (edits, 0),
          "rejections": (negative, 0), "recheck index": (recheck, 30),
          "lock file": (lambda r, size: locktests.lockfile(need, SAMPLES), 0)}
LOW = ["/usr/sbin/taskpolicy", "-b"] if os.path.exists("/usr/sbin/taskpolicy") else []
LOOSE = {"the border": (lambda r, size: looser.border(need), 0), "forget": (lambda r, size: looser.planted(need), 0),
         "trusted lists": (lambda r, size: looser.trusted(need, r, size), 400), "arithmetic": (lambda r, size: looser.arithmetic(need, r, size), 3000),
         "results in the lock": (lambda r, size: locktests.results(need), 0),
         "the same in every process": (lambda r, size: looser.same_everywhere(need, LOW), 0),
         "through AnTT": (lambda r, size: looser.end_to_end(need, LOW), 0),
         "random programs, loose": (lambda r, size: looser.programs(need, r, size), 300),
         "facts across functions": (lambda r, size: projecttests.facts(need), 0),
         "gateways and the lock": (lambda r, size: projecttests.gateways(need), 0),
         "hashes of trees": (lambda r, size: projecttests.hashes(need), 0),
         "random programs, project": (lambda r, size: looser.programs(need, r, size, True), 300),
         # milestone C
         "declared types": (lambda r, size: ctests.declared(need), 0),
         "maps that nothing changes": (lambda r, size: ctests.frozen(need), 0),
         "loop facts as text": (lambda r, size: ctests.texts(need), 0),
         "budgets": (lambda r, size: ctests.budgets(need), 0),
         "proofs on demand": (lambda r, size: ctests.on_demand(need, LOW), 0),
         "random programs, declared": (lambda r, size: ctests.typed_programs(need, r, size), 300),
         # milestone D
         "requirements and types at calls": (lambda r, size: dtests.boundary(need), 0)}
