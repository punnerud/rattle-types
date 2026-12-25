"""Tests of the 25 languages (anyport/). Needs the parsers (pip install -e . brings them) and git; no compiler.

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
from anyport.profiles import ALL, BY                             # noqa: E402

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
                        if "too long" not in str(e):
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
    add = lambda k, n: data.replace(u.text[k], u.text[k] + b"\n" + renamed(p, u, k, n))
    expect("two functions", swap(fare, b"100", b"90"), swap(arrival, b"24", b"12"), False)
    expect("the same function", swap(arrival, b"24", b"23"), swap(arrival, b"24", b"12"), True, "both sides")
    if p.name != "pascal":                                     # there a function also stands in the interface
        expect("one new function each, at the same place", add(arrival, names[0]), add(arrival, names[1]), False)
        expect("a narrower type, and a new caller that breaks it", swap(fare, b"off: Percent", b"off: Hour").replace(b"50)", b"20)").replace(b" 50\n", b" 20\n").replace(b"50L)", b"20L)"), add(share, names[1]), True, "Hour")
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


def language(name, many):
    p = BY[name]
    mutants, n = check_mutants(p, many)
    return name, {"examples": check_examples(p), "mutants": mutants, "merges": check_merges(p), "cache": check_cache(p)}, n


def main(argv):
    many = int(argv[argv.index("--mutants") + 1]) if "--mutants" in argv else 24
    names = [a for a in argv if a in BY] or [p.name for p in ALL]
    failed = 0
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for name, got, n in pool.map(language, names, [many] * len(names)):
            bad = [f"{k}: {x}" for k, xs in got.items() for x in xs]
            failed += len(bad)
            print(f"{'FAIL' if bad else 'ok  '}  {BY[name].title}: {n[0]} functions accepted, {n[1]} refused, {n[2]} of those seen to fail" + "".join("\n    " + x for x in bad), flush=True)
    print(f"{failed} failure(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
