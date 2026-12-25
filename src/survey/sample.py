"""Draws the fixed sample on which the checker is measured, and a development set that has nothing in common with it.

    sample.py            write sample.json, unless it is there (a sample is drawn once, before any work on it)
    sample.py --check    the same draw again: is the file what this script gives for this library?

A function is eligible if its text has a site of one of these kinds, annotations and docstrings apart:
  division   // or % or /, as an operator or with =, but not a string literal on the left of % (formatting)
  shift      << or >>, as an operator or with =
  index      x[e] that is read, written or deleted, where e is no slice
Functions inside functions belong to the outer one. Library source is read as text and never written here: the
file holds names, lines and hashes only.
"""
import ast
import hashlib
import json
import os
import random
import sys
import sysconfig
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from survey import Library, own_text, units

SEED, SIZE, DEV = "rattle-python milestone A", 300, 300   # the repo's old name; kept, the sample is frozen
DIVISION, SHIFT = (ast.FloorDiv, ast.Mod, ast.Div), (ast.LShift, ast.RShift)


def sites(fn):
    """(kind, node) of every place in a function that has an obligation, in the order of the text."""
    out, skip = [], set()
    for n in ast.walk(fn):
        if isinstance(n, ast.AnnAssign):
            skip.add(id(n.annotation))
        elif isinstance(n, ast.arg) and n.annotation:
            skip.add(id(n.annotation))
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.returns:
            skip.add(id(n.returns))

    def walk(n):
        if id(n) in skip:
            return
        if isinstance(n, (ast.BinOp, ast.AugAssign)):
            left = n.left if isinstance(n, ast.BinOp) else n.target
            text = isinstance(left, ast.JoinedStr) or isinstance(left, ast.Constant) and isinstance(left.value, (str, bytes))
            if isinstance(n.op, DIVISION) and not (isinstance(n.op, ast.Mod) and text):
                out.append(("division", n))
            elif isinstance(n.op, SHIFT):
                out.append(("shift", n))
        elif isinstance(n, ast.Subscript) and not isinstance(n.slice, ast.Slice):
            out.append(("index", n))
        for c in ast.iter_child_nodes(n):
            walk(c)
    for s in fn.body:
        walk(s)
    return sorted(out, key=lambda x: (x[1].lineno, x[1].col_offset, -x[1].end_lineno, -x[1].end_col_offset))


def eligible(root):
    """{"module:name": (module, node, is a method)} in a fixed order."""
    out = {}
    for m in sorted(Library(root).mods.values(), key=lambda m: m.name):
        for name, n, meth in units(m):
            key = f"{m.name}:{name}"
            if key in out:
                key += f"@{n.lineno}"
            if sites(n):
                out[key] = (m, n, meth)
    return out


def draw(root):
    all_ = eligible(root)
    names = sorted(all_)
    random.Random(SEED).shuffle(names)
    entry = lambda k: {"name": k, "line": all_[k][1].lineno, "method": all_[k][2],
                       "sites": len(sites(all_[k][1])), "sha256": hashlib.sha256(own_text(*all_[k][:2]).encode()).hexdigest()}
    return {"seed": SEED, "python": sys.version.split()[0], "eligible": len(names),
            "sample": [entry(k) for k in names[:SIZE]], "development": [entry(k) for k in names[SIZE:SIZE + DEV]]}


if __name__ == "__main__":
    path, got = os.path.join(HERE, "sample.json"), draw(sysconfig.get_path("stdlib"))
    if "--check" in sys.argv:
        with open(path, encoding="utf-8") as f:
            same = json.load(f) == got
        print("the same draw" if same else "ANOTHER draw")
        sys.exit(not same)
    if os.path.exists(path):
        sys.exit("sample.json is there already; a sample is drawn once")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(got, f, indent=1)
        f.write("\n")
    print(f"{got['eligible']} functions are eligible; {SIZE} drawn, and {DEV} others for development")
