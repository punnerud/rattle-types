"""Cross-check with Python: goport/samples/cross.py and cross.go hold the same functions.

For each function:
  - its checking tree in each language: Python through pyport/loose.py, Go through golower;
  - `exact`: hashing.shape of the body (locals numbered by first use, parameter kinds left out: a Go slice parameter
    and a Python list parameter differ in the interface, not in the body);
  - `erased`: the same after erasing what only spells the width or a sugar: Wrap nodes, `x op= e` against
    `x = x op e` on a name, and `-1` against `-(1)`. Division nodes are NOT erased: truncdiv and floordiv mean
    different things;
  - where the trees are not identical, how much they share: the fingerprint features of index/features.py (every
    subtree of MIN_NODES nodes or more, hashed with features.fhash in its three kinds: as written, locals numbered,
    names and constants dropped), taken over the checking tree instead of Python's ast, and the share of them that
    both trees have (Jaccard), before and after erasing;
  - the first statement-level difference of the erased trees, as text, so that the reason can be read;
  - the result key (hashing.reuse_key), which holds the language: equal trees in two languages never share a result;
  - outputs on the same inputs in CPython and in a Go binary, which must agree for the first group and differ for
    the d_ group.

    python3 -I goport/run.py crosscheck [--full]
"""
import argparse
import ast
import collections
import dataclasses
import importlib.util
import json
import subprocess
import sys

from index import features as F
from pyport import lang as pylang, loose
from shared import hashing
from shared import tree as T
from . import godump
from .golower import functions
from .proposed import Wrap
from .rules import language

SAMPLES = godump.HERE / "samples"
B = 2**63
INPUTS = {
    "sum_items": [([1, 2, 3],), ([],), ([-5, 7, B - 1, -B],)],
    "sum_indexed": [([1, 2, 3],), ([],), ([-5, 7, B - 1, -B],)],
    "index_of_max": [([3, 9, 2, 9],), ([5],), ([-1, -7],)],
    "clamp": [(5, 0, 3), (-2, 0, 3), (2, 0, 3)],
    "linear_search": [([4, 5, 6], 6), ([4, 5, 6], 7), ([], 1)],
    "gcd": [(12, 18), (18, 12), (7, 0), (0, 5)],
    "count_positive": [([1, -1, 0, 5],), ([],)],
    "reverse_in_place": [([1, 2, 3],), ([],), ([1, 2],)],
    "is_sorted": [([1, 2, 2, 5],), ([3, 1],), ([],)],
    "dot": [([1, 2, 3], [4, 5, 6]), ([2**31, 3], [2**31, 2]), ([1, 2], [1])],
    "fib": [(0,), (1,), (10,), (50,), (90,)],
    "power_of_two": [(0,), (1,), (64,), (96,), (-8,)],
    "abs_diff": [(3, 10), (10, 3), (-5, 5)],
    "digit_sum": [(0,), (12345,), (-12,)],
    "max3": [(1, 2, 3), (3, 2, 1), (-1, -5, -3)],
    "lower_bound": [([1, 3, 5, 7], 4), ([1, 3, 5, 7], 0), ([1, 3, 5, 7], 9), ([], 1)],
    "contains": [([1, 2], 2), ([1, 2], 3)],
    "sign": [(5,), (-5,), (0,)],
    "sum_range": [(0, 10), (-5, 5), (5, 0)],
    "xor_all": [([1, 2, 4],), ([7, 7],)],
    "evens": [([1, 2, 3, 4],), ([],), ([7],)],
    "count_byte": [(b"banana", 97), (b"", 97), (b"\xff\x00\xff", 255)],
    "tally": [([1, 2, 1, 3, 1],), ([],)],
    "d_divide": [(7, 2), (-7, 2), (7, -2), (1, 0)],
    "d_remainder": [(7, 3), (-7, 3), (7, -3)],
    "d_multiply": [(3, 4), (2**32, 2**32), (B - 1, 2)],
    "d_shift": [(3,), (63,), (64,), (70,), (-1,)],
    "d_last": [([1, 2, 3], 0), ([1, 2, 3], -1), ([1, 2, 3], 3)],
    "shift_right": [(-8, 1), (-8, 70), (8, 70), (8, -1)],
}


def erase(x):
    """The tree without what only spells the width or a sugar: see the module docstring."""
    if isinstance(x, Wrap):
        return erase(x.e)
    if isinstance(x, T.Aug) and isinstance(x.target, T.Name):
        return T.Assign((erase(x.target),), T.Op(x.op, erase(x.target), erase(x.e), at=x.at), at=x.at)
    if isinstance(x, T.Un) and x.op == "neg" and isinstance(x.e, T.Const) and type(x.e.v) is int:
        return T.Const(-x.e.v, at=x.at)
    if isinstance(x, T.Loose):
        return dataclasses.replace(x, **{f.name: erase(getattr(x, f.name)) for f in dataclasses.fields(x) if f.name != "at"})
    if isinstance(x, tuple):
        return tuple(erase(y) for y in x)
    return x


def body_shape(f):
    g = dataclasses.replace(f, params=tuple((p[0], None, p[2]) for p in f.params), constants={})
    return hashing.shape(g)


def shape_text(x, out):
    """The text of a subtree with every name and constant dropped (the SHAPE kind of index/features.py)."""
    if isinstance(x, T.Loose):
        out.append(type(x).__name__ + "(")
        for f in dataclasses.fields(x):
            if f.name == "at":
                continue
            v = getattr(x, f.name)
            if isinstance(x, T.Name) and f.name == "id" or isinstance(x, T.Const) and f.name == "v":
                out.append("_,")
                continue
            shape_text(v, out)
            out.append(",")
        out.append(")")
    elif isinstance(x, (tuple, list)):
        out.append("[")
        for y in x:
            shape_text(y, out)
            out.append(",")
        out.append("]")
    else:
        out.append(f"{type(x).__name__}:{x!r}")
    return out


def tree_features(f):
    """The fingerprint features of a checking tree: features.fhash over every subtree of MIN_NODES+ nodes, in the
    three kinds of index/features.py. A kind is added only where its text differs from the kind before it."""
    rename = {}
    for p in f.params:
        rename.setdefault(p[0], len(rename))
    for n in T.walk(f.body):                         # one numbering for the whole function, by first use
        if isinstance(n, T.Name) and n.where in ("local", "shared"):
            rename.setdefault(n.id, len(rename))
    out = set()
    for n in T.walk(f.body):
        if sum(1 for _ in T.walk(n)) < F.MIN_NODES:
            continue
        prev = None
        for kind, s in ((F.EXACT, "".join(hashing.text(n))), (F.NUMBERED, "".join(hashing.text(n, dict(rename)))),
                        (F.SHAPE, "".join(shape_text(n, [])))):
            if s != prev:
                out.add(F.fhash(kind, s))
            prev = s
    return out


def jaccard(a, b):
    return round(len(a & b) / len(a | b), 3) if a | b else 1.0


def first_difference(a, b):
    """The first pair of statements that differ, walking the two bodies together, as short text."""
    rename_a, rename_b = {}, {}
    for p in a.params:
        rename_a.setdefault(p[0], len(rename_a))
    for p in b.params:
        rename_b.setdefault(p[0], len(rename_b))

    def go(xs, ys):
        for x, y in zip(xs, ys):
            tx, ty = "".join(hashing.text(x, rename_a)), "".join(hashing.text(y, rename_b))
            if tx == ty:
                continue
            if type(x) is type(y):
                for f in dataclasses.fields(x):
                    u, v = getattr(x, f.name), getattr(y, f.name)
                    if f.name in ("body", "then", "orelse") and isinstance(u, tuple) and isinstance(v, tuple):
                        got = go(u, v)
                        if got:
                            return got
            return [brief(x), brief(y)]
        if len(xs) != len(ys):
            longer = xs if len(xs) > len(ys) else ys
            return [brief(longer[min(len(xs), len(ys))]) if xs is longer else "(nothing)", brief(longer[min(len(xs), len(ys))]) if ys is longer else "(nothing)"]
        return None
    return go(a.body, b.body)


def brief(x):
    """A node as short text: the constructor names and the leaves, without places."""
    if isinstance(x, T.Name):
        return x.id
    if isinstance(x, T.Const):
        return repr(x.v)
    if isinstance(x, T.Loose):
        parts = []
        for f in dataclasses.fields(x):
            if f.name == "at":
                continue
            v = getattr(x, f.name)
            if v is None or v == () or v is False:
                continue
            parts.append(brief(v))
        return f"{type(x).__name__}({', '.join(parts)})"
    if isinstance(x, tuple):
        return "[" + ", ".join(brief(y) for y in x) + "]"
    return str(x)


def python_trees():
    src = (SAMPLES / "cross.py").read_text()
    tree = ast.parse(src)
    m = loose.Module(tree)
    return {n.name: loose.function(m, n, n.name) for n in tree.body if isinstance(n, ast.FunctionDef)}


def go_trees():
    dump = godump.dump_files([SAMPLES / "cross.go"])
    if dump["errors"]:
        raise RuntimeError(f"Go refuses the samples: {dump['errors'][:3]}")
    trees, refused = {}, {}
    for name, fn, f, why in functions(dump):
        short = name.split(".")[-1]
        if f is None:
            refused[short] = why
        else:
            trees[short] = f
    return dump["header"], trees, refused, dump


def go_sigs():
    """{name: ([parameter types], [result types])}, read from the headers of cross.go, for the harness's driver."""
    import re
    out = {}
    for name, params, result in re.findall(r"^func (\w+)\((.*?)\) (\S+) \{", (SAMPLES / "cross.go").read_text(), re.M):
        out[name] = ([p.split(" ", 1)[1].replace("byte", "uint8") for p in params.split(", ")] if params else [], [result])
    return out


def python_outputs():
    sys.dont_write_bytecode = True                     # no __pycache__ beside the samples
    spec = importlib.util.spec_from_file_location("cross_samples", SAMPLES / "cross.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                       # our own sample file, not a corpus
    out = {}
    for name, ins in INPUTS.items():
        res = []
        for args in ins:
            args = [list(a) if isinstance(a, list) else a for a in args]
            try:
                v = getattr(mod, name)(*args)
                res.append(("ok", v))
            except Exception as e:
                res.append(("err", type(e).__name__))
        out[name] = res
    return out


def go_outputs(sigs):
    """The same calls in a Go binary: the harness's driver around a copy of cross.go."""
    from .harness import driver, to_json
    work = godump.SCRATCH / "crosscheck"
    work.mkdir(parents=True, exist_ok=True)
    (work / "cross.go").write_text((SAMPLES / "cross.go").read_text())
    (work / "main.go").write_text(driver(sigs))
    binary = godump.build([work / "cross.go", work / "main.go"], work / "bin" / "cross")
    calls = [(name, args) for name, ins in INPUTS.items() for args in ins]
    lines = "".join(f"{name}\t{json.dumps([to_json(a, t) for a, t in zip(args, sigs[name][0])])}\n" for name, args in calls)
    p = subprocess.run([*godump.LOW, str(binary)], input=lines, capture_output=True, text=True, env=godump.env(), timeout=120)
    got = [json.loads(l) for l in p.stdout.splitlines()]
    if p.returncode != 0 or len(got) != len(calls):
        raise RuntimeError(f"the Go binary stopped after {len(got)} of {len(calls)} calls: {p.stderr[-800:]}")
    out = collections.defaultdict(list)
    for (name, _), g in zip(calls, got):
        out[name].append(("err", g["p"]) if g["p"] else ("ok", g["r"][0] if len(g["r"]) == 1 else g["r"]))
    return out


def show(r):
    return ["%s" % (v if k == "ok" else "!" + v) for k, v in r]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="every row, not only the summary and the rows that differ")
    a = ap.parse_args(argv)
    py = python_trees()
    header, go, refused, dump = go_trees()
    sigs = go_sigs()
    pyo, goo = python_outputs(), go_outputs(sigs)
    langs = {"python": pylang.PYTHON, "go": language(header)}
    rows, summary = [], collections.Counter()
    for name in INPUTS:
        group = "different" if name.startswith("d_") else "same"
        outs = {"python": show(pyo[name]), "go": show(goo[name])}
        same_out = [("!" if x.startswith("!") else x) == ("!" if y.startswith("!") else y) for x, y in zip(outs["python"], outs["go"])]
        row = {"function": name, "group": group, "outputs agree": all(same_out), "outputs": outs}
        summary[f"{group}: functions"] += 1
        summary[f"{group}: outputs agree on every input"] += all(same_out)
        if name in refused:
            row["go refused"] = refused[name]
            summary[f"{group}: refused by the Go lowering"] += 1
            rows.append(row)
            continue
        fs = {"python": py[name], "go": go[name]}
        er = {k: erase(f) for k, f in fs.items()}
        exact = body_shape(fs["python"]) == body_shape(fs["go"])
        erased = body_shape(er["python"]) == body_shape(er["go"])
        keys = {k: hashing.reuse_key(f, {}, langs[k]) for k, f in fs.items()}
        row.update({"exact": exact, "erased": erased,
                    "features shared": jaccard(tree_features(fs["python"]), tree_features(fs["go"])),
                    "features shared, erased": jaccard(tree_features(er["python"]), tree_features(er["go"])),
                    "result keys differ": keys["python"] != keys["go"]})
        if not erased:
            row["first difference, erased [python, go]"] = first_difference(er["python"], er["go"])
        summary[f"{group}: body identical as lowered"] += exact
        summary[f"{group}: body identical after erasing"] += erased
        summary[f"{group}: result keys differ"] += keys["python"] != keys["go"]
        rows.append(row)
    shared = [r["features shared, erased"] for r in rows if "erased" in r and not r["erased"]]
    out = {"go": header, "summary": dict(summary),
           "not identical after erasing: features shared (min, median, max)":
               [min(shared), sorted(shared)[len(shared) // 2], max(shared)] if shared else None,
           "rows": rows if a.full else [{k: v for k, v in r.items() if k != "outputs" or not r["outputs agree"] or r["group"] == "different"}
                                        for r in rows if not r.get("erased") or r["group"] == "different" or not r["outputs agree"]]}
    json.dump(out, sys.stdout, indent=1, default=repr)
    print()


if __name__ == "__main__":
    main()
