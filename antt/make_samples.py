"""Writes src/Samples.antt and src/Corners.antt: functions as AnTT values, and runs whose answers CPython gave."""
import os
import re
import sys
import textwrap
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import pyport
from pyport import emit_antt as A
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))
from corners import CORNERS

RUNS = [  # sample, function, arguments
    ("numbers", "gcd", [-12, 18]), ("numbers", "gcd", [0, 0]), ("numbers", "gcd", [2**70, -6]),
    ("numbers", "isqrt", [99]), ("numbers", "isqrt", [-1]),
    ("numbers", "mod_pow", [3, 13, -7]), ("numbers", "mod_pow", [3, 1, 0]),
    ("numbers", "round_half_even", [-7, 2]), ("numbers", "round_half_even", [5, -2]),
    ("varint", "encode", [300]), ("varint", "encode", [0]), ("varint", "encode", [-1]),
    ("varint", "decode", [b"\xac\x02\x07", 0]), ("varint", "decode", [b"\xac", 0]),
    ("ean13", "check_digit", [[4, 0, 0, 6, 3, 8, 1, 3, 3, 3, 9, 3]]), ("ean13", "check_digit", [[1]]),
    ("ean13", "valid", [[4, 0, 0, 6, 3, 8, 1, 3, 3, 3, 9, 3, 1]]),
    ("search", "find", [[-5, 1, 1, 4, 9], 4]), ("search", "find", [[], 4]),
    ("rle", "pack", [b"aaab"]), ("rle", "unpack", [b"\x03a\x01b"]), ("rle", "unpack", [b"\x00a"]),
    ("zigzag", "zigzag", [-3, 64]), ("zigzag", "unzigzag", [5]),
    ("lists", "insertion_sort", [[3, -1, 2]]), ("lists", "sieve", [12]), ("lists", "histogram", [b"\1\2\1", -3]),
    ("lists", "histogram", [b"\1\2\1", 2]), ("lists", "median_of_three", [3, 1, 2]), ("lists", "first_nonempty", [b"", b""]),
    ("crc32", "crc32", [b"a", 0]), ("sums", "total", [[5, -7, 2**64]]),
]


def expected(src, fn, args, ret):
    env = {}
    exec(compile(src, fn, "exec"), env)
    try:
        return "ok " + A.val(env[fn](*args), ret)
    except (ValueError, IndexError, ZeroDivisionError) as x:
        return f"err {A.ERR[type(x).__name__]}"


def case(name, module, m, src, fn, args, depth):
    """One run as a theorem, which the kernel proves by computing it."""
    i = [f.name for f in m.funcs].index(fn)
    f = m.funcs[i]
    argv = A.listing([A.val(a, t) for a, (_, t) in zip(args, f.params)])
    return f"pub {name} : run {module} {depth} 40 {i} {argv} ≡ {expected(src, fn, args, f.ret)}\n{name} = refl\n"


def write(file, about, parts):
    """The imports are the names of Core.antt and the rest that the text uses."""
    text = "\n".join(parts)
    words = set(re.findall(r"\w+", text))
    names = []
    for line in open(f"{HERE}/src/Core.antt"):
        m = re.match(r"\s*pub data (\w+)|\s+([a-z][\w ]*) : ", line)
        names += (m[1] or m[2]).split() if m else []
    core = textwrap.fill(", ".join(n for n in names if n in words), 95, initial_indent="    ", subsequent_indent="    ")
    z = ", ".join(n for n in ("negsuc", "pos") if n in words)
    bools = ", ".join(n for n in ("false", "true") if n in words)
    head = [f"-- Written by make_samples.py: {about}", f"from RattleIntegers.Integer use {z}", "from pyport.Core use", core,
            "from pyport.Eval use run", f"from std.Bool use {bools}", "from std.List use List, [], ◌∷◌",
            "from std.Path use refl, ◌≡◌", "", ""]
    open(f"{HERE}/src/{file}", "w").write("\n".join(head) + text)


sources = {n: open(f"{HERE}/../samples/{n}.py").read() for n in dict.fromkeys(r[0] for r in RUNS)}
used = {n: pyport.fwd(s) for n, s in sources.items()}
write("Samples.antt", "the core ASTs of samples/*.py, and runs whose answers CPython gave.",
      [A.module(m, n) for n, m in used.items()] +
      [case(f"{fn}-{k}", n, used[n], sources[n], fn, args, 3) for k, (n, fn, args) in enumerate(RUNS)])
parts, n = [], 0
for k, (what, src, argss) in enumerate(CORNERS):
    m = pyport.fwd(src)
    parts.append(f"-- {what}\n" + A.module(m, f"c{k}"))
    for j, args in enumerate(argss):
        parts.append(case(f"c{k}-run{j}", f"c{k}", m, src, "f", args, 10))
        n += 1
write("Corners.antt", "tests/corners.py, one rule of Python at a time, with CPython's answers.", parts)
print(f"{sum(len(m.funcs) for m in used.values())} functions, {len(RUNS)} runs; {len(CORNERS)} corners, {n} runs")
