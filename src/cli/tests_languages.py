"""Tests of the languages (anyport/). Needs the parsers (pip install -e . brings them) and git; no compiler.

    python3 cli/tests_languages.py [LANGUAGE...] [--mutants N]

  examples   every line marked `want` in lang/*/examples is a problem, and no other line
  mutants    the examples with numbers and operators changed at random: no input of the declared types makes a function that is accepted
             fail (anyport/meaning.py runs the trees; anyport/real.py shows that they mean what the language does)
  merges     two people change two functions, or add one each at the same place: goes through. The same function: stops. One narrows a type
             and the other adds a caller that breaks it: stops
  cache      the second run asks the checker nothing, and a moved function keeps its answer
"""
import os
import random
import re
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "cli")]
from anyport import cache, check, cli, meaning, merge, real      # noqa: E402
from anyport.profiles import ALL, BY, DIALECTS                   # noqa: E402

LANG = ROOT.parent / "lang"
TYPES = (LANG / "rattle.types").read_bytes()


def examples(p):
    return [f for f in sorted((LANG / p.name / "examples").glob("*.*")) if check.language_of(str(f), f.read_bytes()) is p]


def problems(files):
    files = {"rattle.types": TYPES, **files}
    return cli.run(sorted((k, v) for k, v in files.items() if k != "rattle.types"), cache.Off(), None, cli.Tree(files))["problems"]


def check_examples(p):
    out, files = [], {f.name: f.read_bytes() for f in examples(p)}
    want = {(n, i) for n, d in files.items() for i, l in enumerate(d.decode().splitlines(), 1) if re.search(r"\bwant\b\W*$", l)}
    got = problems(files)
    out += [f"missed {n}:{i}" for n, i in sorted(want - {x[:2] for x in got})] + [f"not wanted: {n}:{l}: {w}" for n, l, _, w in got if (n, l) not in want]
    if len(files) < 2 or len(want) < 4:
        out.append(f"{len(files)} files with {len(want)} planted mistakes")
    return out


OPS = [("<=", "<"), (">=", ">"), ("<", "<="), (">", ">="), ("+", "-"), ("-", "+"), ("*", "+"), ("-le", "-lt"), ("-ge", "-gt"), ("-gt", "-ge"), ("-lt", "-le")]


def mutate(p, data, rnd):
    check.read_types(TYPES.decode(), "rattle.types", types := {})
    f = check.File(p, "x", data, types)
    spots = []
    for g in f.functions:
        for c in check.walk(g.body if g.body is not None else g.node) if g.sig else ():
            t = check.text(c)
            if not c.children and (re.fullmatch(r"\d+L?", t) or t in dict(OPS)) and c.is_missing is False:
                spots.append(c)
    for c in sorted(rnd.sample(spots, min(len(spots), rnd.choice((1, 1, 2, 3)))), key=lambda c: -c.start_byte):
        t = check.text(c)
        new = dict(OPS).get(t) or str(rnd.choice((0, 1, 2, 10, 24, 25, 99, 100, 101, 500, 501, 1000001))) + ("L" if t.endswith("L") else "")
        data = data[:c.start_byte] + new.encode() + data[c.end_byte:]
    return data


def check_mutants(p, many):
    changed, out, rnd, accepted, refused, seen = 0, [], random.Random(p.name), 0, 0, 0
    files = [f.read_bytes() for f in examples(p)]
    for i in range(many):
        data = mutate(p, files[i % len(files)], rnd)
        changed += data != files[i % len(files)]
        store = {"rattle.types": TYPES, "x" + p.ext[0]: data}
        c = check.Checked(p, [("x" + p.ext[0], data)], cli.Tree(store), cli.asked(None)(p))
        found, _ = c.run()
        trees = {u.name: u.tree for u in c.units if u.tree is not None}
        starts = sorted(g.line for f in c.files for g in f.functions)
        for f in c.files:
            for g in f.functions:
                unit = c.unit(f, g)
                if unit not in trees or g.trust:
                    continue
                end = next((s for s in starts if s > g.line), 10 ** 9)
                bad = any(g.line <= l < end for _, l, _, _ in found)
                refused, accepted = refused + bad, accepted + (not bad)
                fault = None
                for _ in range(25):
                    xs = [real.value(p, t, rnd) for _, t in g.sig.params]
                    names = [q for q, _ in g.sig.params]
                    for q, size in g.sig.sizes.items():
                        xs[names.index(size)] = len(xs[names.index(q)])
                    if any(t[0] == "must" and not check.refine.holds(t[2], x) for (_, t), x in zip(g.sig.params, xs)):
                        continue
                    try:
                        Contract(trees, c, rnd).call(unit, xs)
                    except meaning.Fault as e:
                        if "too long" not in str(e) and str(e) != "theirs":
                            fault = f"{g.name}({xs}): {e}"
                            break
                seen += bad and fault is not None
                if fault and not bad:
                    out.append(f"accepted, and it fails: {fault}\n{data.decode()}")
    if changed < many / 2:
        out.append(f"only {changed} of {many} mutants differ from the example")
    if not (accepted and refused and seen):
        out.append(f"{accepted} accepted, {refused} refused, {seen} of them seen to fail: the test sees nothing")
    return out[:2], (accepted, refused, seen)


class Contract(meaning.Run):
    """What a callee gives is any value of its declared type: its own mistakes are reported there, and its callers may count on the type."""

    def __init__(self, trees, checked, rnd):
        super().__init__(trees, 5000)
        self.rnd, self.p, self.deep = rnd, checked.p, False
        self.sigs = {checked.unit(f, g): g.sig for f in checked.files for g in f.functions if g.sig}

    def call(self, unit, args):
        if not self.deep:
            self.deep = True
            return super().call(unit, args)
        if self.sigs[unit].trusted and self.rnd.random() < 0.4:  # what is trusted may throw, and a handler has to do with that
            raise meaning.Thrown("theirs")
        t = self.sigs[unit].result
        while True:
            v = real.value(self.p, t, self.rnd)
            if t[0] != "must" or check.refine.holds(t[2], v):
                return v


def renamed(p, units, key, new):
    old = units.name[key]
    text = units.text[key].decode()
    here = [n for n in re.findall(r"[A-Za-z_][\w-]*", text) if p.fold(n) == old]
    return re.sub(rf"(?<![\w-]){re.escape(here[0])}(?![\w-])", new, text).encode() if here else None


def check_merges(p):
    path = next(f for f in examples(p) if f.stem.lower() == "fares")
    data, out = path.read_bytes(), []
    u = merge.Units(p, path.name, data)
    if u.broken:
        return ["the parser does not understand the example"]
    keys = [k for k in u.order if isinstance(k, str)]
    said = lambda a, b: merge.three({"rattle.types": TYPES, path.name: data}, {"rattle.types": TYPES, path.name: a}, {"rattle.types": TYPES, path.name: b}, lambda fs: problems({k: v for k, v in fs.items() if k != "rattle.types"}))

    def expect(what, a, b, stops, word=""):
        if a == data or b == data or a == b:
            out.append(f"{what}: the test changed nothing")
            return
        got = said(a, b)
        if bool(got["stop"]) != stops or word and not any(word in x for x in got["stop"]):
            out.append(f"{what}: {got['stop'] or 'went through'}")
        if not stops and not got["stop"]:
            m = merge.Units(p, path.name, got["files"][path.name])
            for s in (merge.Units(p, path.name, a), merge.Units(p, path.name, b)):
                out.extend(f"{what}: {k} is lost" for k in s.name if s.own[k] != u.own.get(k) and m.own.get(k) != s.own[k])
    fare, arrival, share = (next(k for k in keys if re.sub(r"\W|get", "", k.split(".")[-1].lower()) == n and u.covered[k]) for n in ("fare", "arrival", "share"))
    swap = lambda k, a, b: data.replace(u.text[k], u.text[k].replace(a, b))
    names = ["Get-Newone", "Get-Newtwo"] if p.name == "powershell" else ["newone", "newtwo"]
    def add(k, n):
        new = renamed(p, u, k, n)
        got = data.replace(u.text[k], u.text[k] + b"\n" + new)
        if p.name == "pascal":                                  # there a function is also declared in the interface
            head = lambda t: re.search(rb"^function [^\n]*\n", t, re.M).group(0)
            got = got.replace(head(u.text[k]), head(u.text[k]) + head(new), 1)
        return got
    expect("two functions", swap(fare, b"100", b"90"), swap(arrival, b"24", b"12"), False)
    expect("the same function", swap(arrival, b"24", b"23"), swap(arrival, b"24", b"12"), True, "both sides")
    expect("one new function each, at the same place", add(arrival, names[0]), add(arrival, names[1]), False)
    expect("a narrower type, and a new caller that breaks it", re.sub(rb" 50(\r?\n)", rb" 20\1", swap(fare, b"off: Percent", b"off: Hour").replace(b"50)", b"20)").replace(b"50L)", b"20L)").replace(b"MOVE 50 ", b"MOVE 20 ")), add(share, names[1]), True, "Hour")
    return out


def check_cache(p):
    path = next(f for f in examples(p) if f.stem.lower() == "fares")
    data, out = path.read_bytes(), []
    head = b"<?php\n" if p.name == "php" else b""
    with tempfile.TemporaryDirectory() as d:
        def ask(name, data):
            kept = cache.Cache(d)
            cli.run([(name, data)], kept, None, cli.Tree({"rattle.types": TYPES}))
            return kept.hits, kept.misses
        first, second = ask(path.name, data), ask(path.name, data)
        moved = ask("other" + path.suffix, head + f"{p.comment} a line more\n\n".encode() + data[len(head):])
        changed = ask(path.name, data.replace(b"24", b"12"))
    if not (first[1] >= 5 and second == (sum(first), 0) and moved == second and changed == (second[0] - 1, 1)):
        out.append(f"(kept, checked): {first}, again {second}, moved {moved}, one changed {changed}")
    return out


COBOL = {                                                      # what the language does in silence -> a word of the message
    "BASE and SIZE differ in the CALL": ("01 PART PIC S9(9) COMP-5.", "01 PART PIC S9(4) COMP-5.", "reads it as"),
    "a parameter is changed": ("DIVIDE TOTAL BY SEATS GIVING PART.", "MOVE 1 TO SEATS. DIVIDE TOTAL BY SEATS GIVING PART.", "would see it"),
    "the result does not fit": ("01 PART PIC S9(9) COMP-5.\n       PROCEDURE DIVISION USING TOTAL SEATS PART.", "01 PART PIC S9(3) COMP-5.\n       PROCEDURE DIVISION USING TOTAL SEATS PART.", "PIC S9(3)"),
    "decimals inside a calculation": ("BASE * (100 - CUT-OFF) / 100", "BASE / 100 * (100 - CUT-OFF)", "whole number is needed"),
    "a paragraph": ("MOVE 50 TO CUT-OFF.", "PERFORM OTHER-PART.", "is not read"),
    "ON SIZE ERROR": ("GIVING PART.", "GIVING PART ON SIZE ERROR CONTINUE.", "ON SIZE ERROR"),
    "VALUE is no setting": ("MOVE 50 TO CUT-OFF.", "CONTINUE.", "is not set here"),
    "a REDEFINES": ("01 PRICE PIC S9(9) COMP-5.", "01 PRICE REDEFINES BASE PIC S9(9) COMP-5.", "REDEFINES is not read"),
    "a store past column 72": ("MOVE 50 TO CUT-OFF.", "MOVE 50 TO" + " " * 60 + "CUT-OFF.", "is not"),
}


def check_cobol():
    path = LANG / "cobol/examples/fares.cbl"
    text, out = path.read_text(), []
    before = {w for _, _, _, w in problems({path.name: text.encode()})}
    for what, (a, b, word) in COBOL.items():
        assert a in text, a
        new = {w for _, _, _, w in problems({path.name: text.replace(a, b, 1).encode()})} - before
        if not any(word in w for w in new):
            out.append(f"{what}: {sorted(new) or 'nothing was said'}")
    return out


EDGE = {"c": "int f(int a, int b) { return a %% b; }", "cpp": "int f(int a, int b) { return a %% b; }", "rust": "fn f(a: i64, b: i64) -> i64 { a %% b }", "swift": "func f(_ a: Int, _ b: Int) -> Int { return a %% b }"}


def check_edge(p):
    """The least number by -1: a divisor that is not 0 is not enough where that stops the program."""
    text = EDGE[p.name].replace("%%", "%")
    line = p.comment + " rattle: (a: int, b: NonZero) -> int\n"
    ask = lambda cond: problems_with(f"type NonZero = {cond}\n", {"a" + p.ext[0]: (line + text + "\n").encode()})
    return ["the least number by -1 was accepted"] * (not ask("self != 0")) + ["a positive divisor was refused"] * bool(ask("self >= 1"))


def check_declarations():
    """Declarations that both put at the same place go through only when each declares the function that its side adds."""
    p = BY["c"]
    head = b"#include <stdio.h>\n\nint one(int a);\n\n"
    body = b"int one(int a)\n{\n    return a;\n}\n"
    add = lambda line, n: head.replace(b"a);\n", b"a);\n" + line, 1) + body + (b"\nint " + n + b"(int a)\n{\n    return a;\n}\n" if n else b"")
    out = []
    for what, a, b, stops in (("two prototypes", add(b"int two(int a);\n", b"two"), add(b"int three(int a);\n", b"three"), False),
                              ("two globals", add(b"int x = 1;\n", b"two"), add(b"int y = 2;\n", b"three"), True),
                              ("a prototype of another", add(b"int other(int a);\n", b"two"), add(b"int three(int a);\n", b"three"), True),
                              ("a changed line", add(b"", b"two").replace(b"stdio", b"stdlib"), add(b"", b"three").replace(b"stdio", b"string"), True)):
        try:
            got = merge.file3(p, "x.c", head + body, a, b)
            stopped = False
        except merge.Overlap:
            got, stopped = b"", True
        if stopped != stops or not stops and not (b"int two(int a);" in got and b"int three(int a);" in got):
            out.append(f"{what}: {'stopped' if stopped else 'went through'}")
    return out


def check_qualified():
    """`Other.fa(a)` is not the fa of this file, and `Q.fa(a)` is."""
    p, out = BY["java"], []
    source = (b"class Q {\n    // rattle: (a: 1 <= self <= 10) -> 1 <= self <= 10\n    static int fa(int a) { return a; }\n"
              b"    // rattle: (a: 1 <= self <= 10) -> 1 <= self <= 10\n    static int fb(int a) { int r = WHO.fa(a); return r; }\n}\n")
    for who, fine in ((b"Q", True), (b"Other", False)):
        got = problems({"Q.java": source.replace(b"WHO", who)})
        if bool(got) == fine:
            out.append(f"{who.decode()}.fa: {got or 'accepted'}")
    return out


def check_methods():
    """A method that reads fields of its object: what could change them, or call it unchecked, is refused."""
    line = b"    # rattle: (self: {seats: 1 <= self <= 500}) -> int\n"
    head = b"class Trip:\n    # rattle:trust it talks to the database\n    def reset(self):\n        self.seats = 0\n\n"
    out = []
    for what, body, fine in (("reads a field", b"    def f(self):\n        return 100 // self.seats\n", True),
                             ("calls what is not checked, then reads", b"    def f(self):\n        self.reset()\n        return 100 // self.seats\n", False),
                             ("sets the field", b"    def f(self):\n        self.seats = 0\n        return 100 // self.seats\n", False),
                             ("reads a field its line lacks", b"    def f(self):\n        return 100 // self.price\n", False),
                             ("sets self anew", b"    def f(self):\n        self = 0\n        return 100 // self.seats\n", False),
                             ("is called from checked code", b"    def f(self):\n        return 100 // self.seats\n\n    # rattle: () -> int\n    def g(self):\n        return self.f()\n", False)):
        got = problems({"trip.py": head + line + body})
        if bool(got) == fine:
            out.append(f"{what}: {got or 'accepted'}")
    got = problems({"trip.py": line.strip() + b"\ndef f():\n    return 100 // self.seats\n"})
    if not got:
        out.append("a function that is no method took a self")
    other = b"  // rattle: () -> int\n  int r() { seats = 0; return 1; }\n"
    for ext, dot in (("java", b"."), ("cs", b"."), ("cpp", b"->")):          # here a field is also set without saying whose it is
        for what, body, fine in (("reads", b"", True), ("sets seats", b"seats = 0; ", False), ("counts down", b"this" + dot + b"seats--; ", False),
                                 ("loops over it", b"for (seats = 0; seats < 3; seats++) { } ", False), ("calls one that sets it", b"int a = r(); ", False)):
            got = problems({f"Trip.{ext}": b"class Trip { int seats;\n" + other + b"  // rattle: (this: {seats: 1 <= self <= 500}) -> int\n  int f() { "
                            + body + b"return 100 / this" + dot + b"seats; }\n};\n"[:None if ext == "cpp" else -2] + (b"" if ext == "cpp" else b"\n")})
            if bool(got) == fine:
                out.append(f"{ext}, {what}: {got or 'accepted'}")
    return out


def check_caught():
    """After a try that was cut short, nothing that it sets is known; and what is not read of catching is refused."""
    head = b"# rattle: (x: int) -> 1 <= self <= 9\n# rattle:trust it reads a file\ndef g(x):\n    raise ValueError\n\n"
    tries = lambda first, inside, handler, after: b"def f(x):\n" + b"".join(b"    " + l + b"\n" for l in (first, b"try:", *(b"    " + i for i in inside), *handler, after))
    out, catch = [], b"except ValueError:"
    for what, code, fine in (("set in both", tries(b"n = 0", (b"n = g(x)",), (catch, b"    n = 1"), b"return 9 // n"), True),
                             ("set in the try only", tries(b"n = 1", (b"n = 0", b"n = g(x)"), (catch, b"    pass"), b"return 9 // n"), False),
                             ("used in the handler", tries(b"n = 1", (b"n = 0", b"n = g(x)"), (catch, b"    return 9 // n"), b"return 9 // n"), False),
                             ("a list that grew", tries(b"n = [1]", (b"n.append(2)", b"x = g(x)"), (catch, b"    return n[1]"), b"return n[1]"), False),
                             ("a division that is caught", tries(b"n = 1", (b"return 9 // x",), (b"except ZeroDivisionError:", b"    return 0"), b"return n"), False),
                             ("the error takes a name", tries(b"n = 1", (b"g(x)",), (b"except ValueError as n:", b"    return 9 // n"), b"return 9 // n"), False),
                             ("finally", tries(b"n = 1", (b"n = g(x)",), (catch, b"    n = 1", b"finally:", b"    n = 0"), b"return 9 // n"), False),
                             ("else", tries(b"n = 1", (b"g(x)",), (catch, b"    return 0", b"else:", b"    n = 0"), b"return 9 // n"), False)):
        got = problems({"a.py": head + b"# rattle: (x: int) -> int\n" + code})
        if bool(got) == fine:
            out.append(f"{what}: {got or 'accepted'}")
    return out


def check_found_by_agents():
    """What agents that had never seen the tool stumbled over, or found to be wrong."""
    out = []
    for f in sorted((LANG / "sql/examples").glob("*.sql")):    # the dialects are not in the table of languages: their examples are held here
        if check.language_of(str(f), f.read_bytes()).name in DIALECTS:
            want = {i for i, l in enumerate(f.read_text().splitlines(), 1) if re.search(r"\bwant\b\W*$", l)}
            got = {l for _, l, _, _ in problems({f.name: f.read_bytes()})}
            out += [f"{f.name}: wanted {sorted(want)}, got {sorted(got)}"] * (want != got or not want)
    keys = "// rattle: (xs: [5 <= self <= 9]) -> int\nfunction f(xs) {\n  let r = 5;\n  for (const x WORD xs) {\n    r = x;\n  }\n  return r;\n}\n"
    plpgsql = "-- rattle: (a: 0 <= self <= 9, b: 1 <= self <= 9) -> int\ncreate function f(a int, b int) returns int LANGUAGE as $$\nBODY\n$$;\n"
    pg = lambda body, language="language plpgsql": plpgsql.replace("LANGUAGE", language).replace("BODY", body)
    cobol = (LANG / "cobol/examples/fares.cbl").read_text()
    for name, text, fine in (
            ("for-of runs over the items", ("a.js", keys.replace("WORD", "of")), True),
            ("for-in runs over the keys", ("a.js", keys.replace("WORD", "in")), False),
            ("for-in in TypeScript", ("a.ts", keys.replace("WORD", "in").replace("(xs) {", "(xs: number[]): number {")), False),
            ("Math.ceil", ("a.js", "// rattle: (n: 1 <= self <= 100) -> 1 <= self <= 7\nfunction f(n) {\n  return Math.ceil(n / 15);\n}\n"), True),
            ("Math.ceil goes higher than that", ("a.js", "// rattle: (n: 1 <= self <= 100) -> 1 <= self <= 6\nfunction f(n) {\n  return Math.ceil(n / 15);\n}\n"), False),
            ("a quotient of two that vary", ("a.js", "// rattle: (a: 0 <= self <= 50, b: 2 <= self <= 9) -> 0 <= self <= 25\nfunction f(a, b) {\n  return Math.floor(a / b);\n}\n"), True),
            ("that quotient may be higher", ("a.js", "// rattle: (a: 0 <= self <= 50, b: 2 <= self <= 9) -> 0 <= self <= 24\nfunction f(a, b) {\n  return Math.floor(a / b);\n}\n"), False),
            ("a count over the items", ("a.go", "package a\n\n// rattle: (xs: [int]) -> 0 <= self\nfunc f(xs []int) int {\n\tn := 0\n\tfor _, x := range xs {\n\t\tif x > 3 {\n\t\t\tn++\n\t\t}\n\t}\n\treturn n\n}\n"), True),
            ("a branch that no run comes to", ("a.py", "# rattle: (a: int, b: 1 <= self <= 9) -> 0 <= self <= 9\ndef f(a, b):\n    if b < 1:\n        return a\n    return b\n"), True),
            ("a branch that one run comes to", ("a.py", "# rattle: (a: int, b: 0 <= self <= 9) -> 0 <= self <= 9\ndef f(a, b):\n    if b < 1:\n        return a\n    return b\n"), False),
            ("a division in such a branch", ("a.py", "# rattle: (a: int, b: 1 <= self <= 9) -> int\ndef f(a, b):\n    if b > 9:\n        return b // a\n    return b\n"), True),
            ("a division after a loop that may not end so", ("a.py", "# rattle: (a: int, b: 1 <= self <= 9) -> int\ndef f(a, b):\n    while b < 5:\n        b += 1\n    if b > 4:\n        return b // a\n    return b\n"), False),
            ("a quotient by what a local holds", ("a.go", "package a\n\n// rattle: (a: 0 <= self <= 400, b: 1 <= self <= 9) -> 0 <= self <= 400\nfunc f(a int, b int) int {\n\tc := b * 4\n\treturn a / c\n}\n"), True),
            ("such a quotient below 0", ("a.go", "package a\n\n// rattle: (a: -1 <= self <= 400, b: 1 <= self <= 9) -> 1 <= self <= 400\nfunc f(a int, b int) int {\n\tc := b * 4\n\treturn a / c\n}\n"), False),
            ("the text at the top of a function", ("a.py", '# rattle: (a: int) -> int\ndef f(a):\n    """What it does."""\n    return a\n'), True),
            ("enumerate", ("a.py", "# rattle: (xs: [int; 1]) -> 0 <= self\ndef f(xs):\n    best = 0\n    for i, x in enumerate(xs):\n        if x > xs[best]:\n            best = i\n    return best\n"), True),
            ("enumerate gives the place first", ("a.py", "# rattle: (xs: [int; 1]) -> 0 <= self\ndef f(xs):\n    best = 0\n    for i, x in enumerate(xs):\n        best = x\n    return best\n"), False),
            ("enumerate over a list that grows", ("a.py", "# rattle: (xs: [int]) -> int\ndef f(xs):\n    n = 0\n    for i, x in enumerate(xs):\n        xs.append(i)\n    return n\n"), False),
            ("PL/pgSQL", ("a.sql", pg("begin return a / b; end;")), True),
            ("PL/pgSQL: the other way round", ("a.sql", pg("begin return b / a; end;")), False),
            ("another language in the dollars", ("a.sql", pg("begin return a / b; end;", "language plpython3u") + pg("begin return a; end;").replace("function f(", "function g(")), False),
            ("PL/pgSQL: # is an operator", ("a.sql", pg("begin return a # b; end;")), False),
            ("PL/pgSQL: a variable without a value", ("a.sql", pg("declare x int; begin return x; end;")), False),
            ("PL/pgSQL: a parameter declared again", ("a.sql", pg("declare a int := 0; begin return b / 1; end;")), False),
            ("PL/pgSQL: the loop's own variable", ("a.sql", pg("declare i int := 0; begin for i in 1..3 loop null; end loop; return i; end;")), False),
            ("PL/pgSQL: a function that is there twice", ("a.sql", pg("begin return a; end;") * 2), False),
            ("PL/pgSQL: an error that is raised", ("a.sql", pg("begin raise exception 'no'; end;")), False)):
        got = problems({text[0]: text[1].encode()})
        if bool(got) == fine:
            out.append(f"{name}: {got or 'accepted'}")
    # a switch: a branch that is chosen by the value, and what could be taken for something else
    c = "// rattle: (k: int) -> 0 <= self <= 30\nint f(int k) { int r = 0; %s return r; }\n"
    for body, says in (("switch (k) { case 1: r = 10; break; case 2: case 3: r = 20; break; default: r = 30; }", None),
                       ("switch (k) { case 1: r = 31; break; default: r = 30; }", "breaks its type"),
                       ("switch (k) { case 1: r = 100; case 2: r = 20; break; default: r = 0; }", "runs on into the next one"),
                       ("switch (k) { case 1: if (k > 0) { break; } r = 9; break; default: r = 1; }", "in the middle of the branch"),
                       ("while (r < 5) { switch (k) { case 1: break; default: r = 1; } r += 1; }", None),
                       ("switch (k) { case FOO: r = 1; break; default: r = 2; }", "only numbers, texts"),
                       ("switch (k) { case 1: r = 1; break; case 1: r = 2; break; }", "two branches"), ("switch (g(k)) { case 1: r = 1; }", "put it in a variable"),
                       ("switch (k) { case 0: break; default: r = 30 / k * 0; }", None), ("switch (k) { case 1: break; default: r = 30 / k * 0; }", "divisor may be 0")):
        got = problems({"a.c": (c % body).encode()})
        if (says is None) != (not got) or says and not any(says in x[3] for x in got):
            out.append(f"switch, {body}: {got}")
    line = "rattle: (k: int) -> 0 <= self <= 30\n"
    for file, code, says in (
            ("a.rs", "// " + line + "fn f(k: i32) -> i32 {\n    match k {\n        1 => 5,\n        x => x,\n    }\n}\n", "only numbers, texts"),
            ("a.rs", "// " + line + "fn f(k: i32) -> i32 {\n    match k {\n        1 if k > 3 => 5,\n        _ => 0,\n    }\n}\n", "does not read"),
            ("a.scala", "object A {\n  // " + line + "  def f(k: Int): Int = k match {\n    case 1 => 10\n  }\n}\n", "this error may be reached"),
            ("a.php", "<?php\n// " + line + "function f(int $k): int { $r = 0; while ($r < 3) { switch ($k) { case 1: continue; default: $r = 3; } } return $r; }\n", "does not go on with the loop"),
            ("a.go", "package a\n\n// " + line + "func f(k int) int {\n\tr := 0\n\tswitch k {\n\tcase 1:\n\t\tr = 100\n\t\tfallthrough\n\tcase 2:\n\t\tr = 20\n\t}\n\treturn r\n}\n", "fallthrough"),
            ("a.cs", "class A {\n  // " + line + "  static int F(int k) { return k switch { > 5 => 10, _ => 0 }; }\n}\n", "does not read"),
            ("a.sh", "# " + line + "f() {\n  local k=$1\n  case $k in\n    1) echo 10 ;;\n    *) echo 0 ;;\n  esac\n}\n", "does not read")):
        got = problems({file: code.encode()})
        if not any(says in x[3] for x in got):
            out.append(f"switch, {file}, {says}: {got}")
    # maps: a value is read only where its key is there
    for args, body, says in (("m, k, j", "return m[k]", "the key may not be there"), ("m, k, j", "if k in m:\n        return m[j]\n    return 0", "the key may not be there"),
                             ("m, k, j", "if k in m:\n        k = j\n        return m[k]\n    return 0", "the key may not be there"), ("m, k, j", "if k not in m:\n        return 0\n    return m[k]", None),
                             ("m, k, j", "if k in m or j in m:\n        return m[k]\n    return 0", "the key may not be there"), ("m, k, j", "return m.get(k)", "may be missing"),
                             ("m, k, j", "return m.get(k, 200)", "breaks its type"), ("m, k, j", "m[k] = 5\n    return 0", "only read"), ("m, k, j", "q = m\n    return 0", "another name for the same map"),
                             ("m, k, j", "if 3 in m:\n        return m[3]\n    return 0", "the keys are text"), ("m, k, j", "if k in m and j in m:\n        return min(m[k], m[j])\n    return 0", None),
                             ("m, k, j", "if k in m:\n        x = drop(m)\n        return m[k]\n    return 0", "the key may not be there")):
        got = problems({"a.py": ("# rattle:trust it takes keys away\n# rattle: (m: [text: 0 <= self <= 100]) -> int\ndef drop(m):\n    m.clear()\n    return 0\n\n\n"
                                 f"# rattle: (m: [text: 0 <= self <= 100], k: text, j: text) -> 0 <= self <= 100\ndef f({args}):\n    {body}\n").encode()})
        if (says is None) != (not got) or says and not any(says in x[3] for x in got):
            out.append(f"map, {body}: {got}")
    line = "// rattle: (m: [text: int], k: text, j: text) -> int\n"
    for file, code, says in (("a.cpp", line + "int f(std::map<std::string, int>& m, const std::string& k, const std::string& j) { return m[k]; }\n", "of a map only"),
                             ("a.kt", line + "fun f(m: Map<String, Int>, k: String, j: String): Int { return m[k] }\n", "may be missing"),
                             ("a.js", line + "function f(m, k, j) { return m[k]; }\n", "of a map only"), ("a.js", line + "function f(m, k, j) { return m.get(k) ?? 7 + 1; }\n", "put parentheses"),
                             ("A.java", "class A {\n" + line + "static int f(Map<String, String> m, String k, String j) { return 0; }\n}\n", "no whole number"),
                             ("A.java", "class A {\n" + line + "static int f(Map<String, Integer> m, String k, String j) { if (m.containsKey(k) && m.containsKey(j) && m.get(k) == m.get(j)) { return 1; } return 0; }\n}\n", "two objects"),
                             ("A.java", "class A {\n// rattle: (a: int) -> int\nstatic int f(int a) { Integer x = a; Integer y = a; return x == y ? 1 : 0; }\n}\n", "compares such objects"),
                             ("a.c", line + "int f(int m, int k, int j) { return 0; }\n", "maps are not read in C")):
        got = problems({file: code.encode()})
        if not any(says in x[3] for x in got):
            out.append(f"map, {file}, {says}: {got}")
    # numbers that are written out are counted in the language's int, also where the result goes into a wider one
    wide = {"A.java": "class A {\n  // rattle: (a: int) -> 0 <= self\n  static long f(int a) { return %s; }\n}\n",
            "a.c": "// rattle: (a: int) -> 0 <= self\nlong long f(int a) { return %s; }\n", "a.cpp": "// rattle: (a: int) -> 0 <= self\nlong long f(int a) { return %s; }\n",
            "a.cs": "class A {\n  // rattle: (a: int) -> 0 <= self\n  static long F(int a) { return %s; }\n}\n",
            "a.kt": "// rattle: (a: int) -> 0 <= self\nfun f(a: Int): Long { return %s }\n",
            "a.scala": "object A {\n  // rattle: (a: int) -> 0 <= self\n  def f(a: Int): Long = %s\n}\n",
            "a.sql": "-- rattle: (a: int) -> 0 <= self\ncreate function f(a int) returns bigint language plpgsql as $$\nbegin\n  return %s;\nend; $$;\n",
            "a.rs": "// rattle: (a: int) -> 0 <= self\nfn f(a: i32) -> i64 { %s }\n", "a.go": "package a\n\n// rattle: (a: int) -> 0 <= self\nfunc f(a int32) int64 { return %s }\n"}
    for file, code in wide.items():
        exact = file in ("a.rs", "a.go")
        cases = [("1000000 * 1000000", exact), ("- (1000000) * -1000000", exact), ("1000 * 1000", True), ("3000000000", True)]
        if not exact and file != "a.sql":
            cases += [("1000000L * 1000000", file not in ("a.c", "a.cpp") or None), ("1000000 * 1000000 + 1L", False), ("0xFFFFFFFF", True if file == "a.kt" else False)]
        if file in ("a.c", "a.cpp"):
            cases += [("1000000LL * 1000000", True), ("2 - 1u", True), ("4294967295u + 1u - 1", True)]
        for body, good in cases:
            got = problems({file: (code % body).encode()})
            if good is not None and good != (not got):
                out.append(f"{file}, {body}: {got}")
    for name, body, says in (("both ends", "a // 4 + 7", "can show 0 <= self <= 19"), ("one end", "max(a, b)", "can show 0 <= self."), ("no end", "a * b", "finds no end of it")):
        got = problems({"a.py": f"# rattle: (a: 0 <= self <= 50, b: int) -> 0 <= self <= 10\ndef f(a, b):\n    return {body}\n".encode()})
        if len(got) != 1 or says not in got[0][3]:
            out.append(f"what can be shown, {name}: {got}")
    first = next(l for l in cobol.splitlines() if re.search(r"(?i)procedure division", l))
    named = cobol.replace(first, first + "\n       MAIN-PARA.", 1) if first.rstrip().endswith(".") else cobol
    if {w for *_, w in problems({"fares.cbl": named.encode()})} != {w for *_, w in problems({"fares.cbl": cobol.encode()})}:
        out.append("COBOL: the name of a paragraph changes what is said")
    return out


def problems_with(types, files):
    return cli.run(sorted(files.items()), cache.Off(), None, cli.Tree({"rattle.types": types.encode(), **files}))["problems"]


def language(name, many):
    p = BY[name]
    mutants, n = check_mutants(p, many)
    return name, {"examples": check_examples(p), "mutants": mutants, "merges": check_merges(p), "cache": check_cache(p),
                  "cobol": check_cobol() if name == "cobol" else [], "edge": check_edge(p) if name in EDGE else []}, n


def main(argv):
    many = int(argv[argv.index("--mutants") + 1]) if "--mutants" in argv else 24
    names = [a for a in argv if a in BY] or [p.name for p in ALL]
    failed = 0
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for name, got, n in pool.map(language, names, [many] * len(names)):
            bad = [f"{k}: {x}" for k, xs in got.items() for x in xs]
            failed += len(bad)
            print(f"{'FAIL' if bad else 'ok  '}  {BY[name].title}: {n[0]} functions accepted, {n[1]} refused, {n[2]} of those seen to fail" + "".join("\n    " + x for x in bad), flush=True)
    if names == [p.name for p in ALL]:
        bad = check_declarations()
        failed += len(bad)
        print(f"{'FAIL' if bad else 'ok  '}  declarations of new functions" + "".join("\n    " + x for x in bad))
        bad = check_qualified()
        failed += len(bad)
        print(f"{'FAIL' if bad else 'ok  '}  a function called by the name of another module" + "".join("\n    " + x for x in bad))
        bad = check_methods()
        failed += len(bad)
        print(f"{'FAIL' if bad else 'ok  '}  methods that read fields of their object" + "".join("\n    " + x for x in bad))
        bad = check_caught()
        failed += len(bad)
        print(f"{'FAIL' if bad else 'ok  '}  errors that are caught" + "".join("\n    " + x for x in bad))
        bad = check_found_by_agents()
        failed += len(bad)
        print(f"{'FAIL' if bad else 'ok  '}  what agents found" + "".join("\n    " + x for x in bad))
    print(f"{failed} failure(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
