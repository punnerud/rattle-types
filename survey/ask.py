"""Writes the file to ask a person or a model for suggestions: the unknown obligations of the development halves that
a suggestion is most likely to settle, each with its goal, what is known on the way to it, and the source lines.

    ask.py [--tag C] [--count 30] [--out scratch/c/ask.json]

Nothing is asked here: this only writes the questions. The answers go to scratch/c/suggestions.json (or $SUGGESTIONS),
which shared/demand.py reads; its form is in the file that this writes, under "answer". Every answer is a candidate
and nothing more: a loop fact is proved by AnTT like any other (it must hold before the loop, and a turn must keep it),
and a type becomes an assumption of the class `suggested`, which counts as guessed.

Only the development halves are read, never the frozen sample or the typed test half.

The value of an obligation, highest first:
  1. its reason is a loop ("a number or length that a loop changes"): a loop fact is checked in full, so a result that
     rests on one has no new assumption;
  2. then a reason that a parameter's type would settle (nothing is known of an argument, an item of a container);
  3. within each, the functions with the most unknown obligations of the same reason first: one answer, many results.
"""
import ast
import json
import os
import sys
import sysconfig

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
sys.path[:0] = [HOME, HERE]
from sample import sites
from survey import Library, units
from pyport import declared, lang, project
from shared import check as K, prove as P

LOOP = "a number or length that a loop changes"
TYPE = ("nothing is known of an argument or its length", "an item or slice of a container", "no sequence or map of the language itself")
ANSWER = {
    "file": "scratch/c/suggestions.json, or the file that $SUGGESTIONS names",
    "form": {"<unit>": [{"kind": "invariant", "loop": "<the line of the loop's head, or leave it out for any loop of the function>",
                         "text": "i + j <= len(xs)"},
                        {"kind": "type", "param": "<a parameter's name>", "type": {"kind": "list", "item": {"kind": "tuple", "items": [{"kind": "int"}, {"kind": "int"}]}}}]},
    "invariant": "comparisons (<, <=, ==, >=, >, chained) of sums of the function's local names of numbers, len(name) and "
                 "whole numbers, each with a whole factor at most; nothing else is read. Give what holds before the loop and after every turn.",
    "type": "kind is one of int, bool, float, none, text, bytes, tuple, list, map, set; opt: true if it may be None; items: "
            "a tuple's item types; item: the type of each item of a list, set or tuple of any length, or of each value of a map.",
    "line": "an entry may have \"line\": N to be tried for the obligation on that line only.",
}


def option(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def rows(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def corpus(typed_half):
    """(the units, the project's modules) of the library, or of the typed packages."""
    if typed_half:
        import typed
        lib = typed.Corpus()
        all_ = typed.eligible(lib)
    else:
        lib, all_ = Library(sysconfig.get_path("stdlib")), {}
        for m in sorted(lib.mods.values(), key=lambda m: m.name):
            for name, n, meth in units(m):
                key = f"{m.name}:{name}"
                if key in all_:
                    key += f"@{n.lineno}"
                if sites(n):
                    all_[key] = (m, n, meth)
    mods = project.Modules({name: (m.tree, m.lines, m.package) for name, m in lib.mods.items()}, declared=lambda ms: declared.Declared(ms))
    return all_, mods


def main():
    tag, count = option("--tag", "C"), int(option("--count", "30"))
    out = option("--out", os.path.join(HOME, "scratch", "c", "ask.json"))
    picked = []
    for typed_half, which in ((False, "development"), (True, "typed-development")):
        for r in rows(os.path.join(HOME, "scratch", f"{which}-{tag}.jsonl")):
            for reason, rank in ((LOOP, 0), *((t, 1) for t in TYPE)):
                same = [s for s in r["sites"] if s["result"] == "unknown" and s.get("reason", "").startswith(reason)]
                if same:
                    picked.append((rank, -len(same), r["name"], typed_half, reason, same))
    picked.sort(key=lambda x: x[:3])
    asked, loaded = [], {}
    for rank, _, name, typed_half, reason, same in picked:
        if len(asked) >= count:
            break
        if typed_half not in loaded:
            loaded[typed_half] = corpus(typed_half)
        all_, mods = loaded[typed_half]
        m, n, _ = all_[name]
        info, node = mods.node(name)
        run = K.check(project.translate(mods, info, node, name.partition(":")[2]), lang.PYTHON, mods.project.context(name), {"templates": True})
        first = same[0]
        key = next((k for k in run.sites if k[1][0] == first["line"] and ast.unparse(next(x for kind, x in sites(n) if (x.lineno, x.col_offset, x.end_lineno, x.end_col_offset) == k[1]))[:80] == first["text"]), None)
        goal, known = "", []
        if key is not None and run.sites[key].goals:
            g = run.sites[key].goals[0]
            goal = " and ".join(P.words(run, f) for f in g.formulas if f[0] != "prop")
            mentioned = set().union(*(P.atoms(f) for f in g.formulas))
            known = list(dict.fromkeys(P.words(run, h[0]) for h in g.hyps if h[0][0] != "prop" and P.atoms(h[0]) & mentioned))[:12]
        loops = sorted({x.lineno for x in ast.walk(n) if isinstance(x, (ast.For, ast.While)) and x.lineno <= first["line"] <= x.end_lineno})
        start, end = n.lineno, min(n.end_lineno, n.lineno + 79)
        asked.append({
            "unit": name, "corpus": "typed packages" if typed_half else "standard library", "why": reason,
            "candidate wanted": "invariant" if rank == 0 else "type",
            "obligations": [{"line": s["line"], "kind": s["kind"], "text": s["text"]} for s in same],
            "goal": goal or "(the checker states no goal here: " + first.get("reason", "") + ")", "known on the way": known,
            "loops around it, by line": loops, "parameters": [a.arg for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs],
            "source": {"first line": start, "lines": m.lines[start - 1:end], "cut": end < n.end_lineno},
        })
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"what": "unknown obligations of the development halves, the most valuable first; see survey/ask.py", "answer": ANSWER, "asked": asked}, f, indent=1, ensure_ascii=False)
    print(f"{len(asked)} obligations to ask about, of {len(picked)} candidates; written to {os.path.relpath(out, HOME)}")


if __name__ == "__main__":
    main()
