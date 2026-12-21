"""Results side by side: compare.py NAME=FILE.jsonl .. [--moves]. One column per file of per-site results (as measure.py
writes them); with --moves, what changed per site between the first file and each other one.

The grades of a proved or moved obligation are those of shared/assume.py: no assumption; only declared or stated ones
(annotations, stubs, and the stated assumptions name, self, closed, library); at least one guessed."""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from shared import assume


def load(path):
    with open(path, encoding="utf-8") as f:
        return {r["name"]: r for r in map(json.loads, f)}


def state(s):
    if s["result"] == "none":
        return "no obligation"
    if s.get("trivial"):
        return "trivial"
    if s.get("repeat"):
        return "repeated"
    if s["result"] in ("proved", "moved"):
        return f"{s['result']}, {assume.grade(s.get('assumes', ()))}"
    return s["result"]


def main():
    files = [a.split("=", 1) for a in sys.argv[1:] if "=" in a]
    data = [(name, load(path)) for name, path in files]
    rows = [("functions", lambda rs, ss: len(rs)), ("sites", lambda rs, ss: len(ss)),
            ("sites without an obligation", lambda rs, ss: sum(s["result"] == "none" for s in ss)),
            ("  of them only under a guess", lambda rs, ss: sum(s["result"] == "none" and assume.grade(s.get("assumes", ())) == "guessed" for s in ss)),
            ("obligations", lambda rs, ss: sum(s["result"] != "none" for s in ss)),
            ("  trivial or repeated (all proved)", lambda rs, ss: sum(state(s) in ("trivial", "repeated") for s in ss))]
    other = lambda ss: [s for s in ss if state(s) not in ("no obligation", "trivial", "repeated")]
    rows.append(("  the others", lambda rs, ss: len(other(ss))))
    for st in ("proved", "moved", "refuted", "unknown", "not tried"):
        rows.append((f"    {st}", lambda rs, ss, st=st: sum(s["result"] == st for s in other(ss))))
        if st in ("proved", "moved"):
            for g, text in (("none", "with no assumption"), ("declared", "only declared or stated ones"), ("guessed", "with a guessed one")):
                rows.append((f"      {text}", lambda rs, ss, st=st, g=g: sum(state(s) == f"{st}, {g}" for s in other(ss))))
            rows.append(("      (only annotations and stubs)", lambda rs, ss, st=st: sum(s["result"] == st and assume.written(s.get("assumes", ())) for s in other(ss))))
    rows.append(("  proved, of the others", lambda rs, ss: f"{100 * sum(s['result'] == 'proved' for s in other(ss)) / max(1, len(other(ss))):.1f}%"))
    rows.append(("  proved with no guessed assumption, of the others", lambda rs, ss: f"{100 * sum(state(s) in ('proved, none', 'proved, declared') for s in other(ss)) / max(1, len(other(ss))):.1f}%"))
    rows.append(("every proved obligation, the trivial and repeated too", lambda rs, ss: sum(s["result"] == "proved" for s in ss)))
    for g, text in (("none", "with no assumption"), ("declared", "only declared or stated ones"), ("guessed", "with a guessed one")):
        rows.append((f"  {text}", lambda rs, ss, g=g: sum(s["result"] == "proved" and assume.grade(s.get("assumes", ())) == g for s in ss)))
    rows.append(("  of the declared: on checked declarations only", lambda rs, ss: sum(s["result"] == "proved" and assume.standing(s.get("assumes", ())) == "checked" for s in ss)))
    # milestone D: what crosses the border of a function. "-" where the results were made before it was looked at
    has = lambda rs: any("border" in r for r in rs)
    edge = lambda rs, what, *results: sum(b["what"] == what and (not results or b["result"] in results) for r in rs for b in r.get("border", ())) if has(rs) else "-"
    asks = lambda rs, test=lambda a: True: sum(test(a) for r in rs for a in r.get("asks", ())) if has(rs) else "-"
    for what, text in (("argument", "an argument's declared type, at a call"), ("return", "a declared result type, at a return"), ("requirement", "what the callee asks, at a call")):
        rows.append((text, lambda rs, ss, what=what: edge(rs, what)))
        rows.append(("  proved (checked)", lambda rs, ss, what=what: edge(rs, what, "proved")))
        if what == "requirement":
            rows.append(("  moved on to the caller's callers", lambda rs, ss, what=what: edge(rs, what, "moved")))
        rows.append(("  unknown", lambda rs, ss, what=what: edge(rs, what, "unknown", "refuted")))
        rows.append(("  not tried", lambda rs, ss, what=what: edge(rs, what, "not tried")))
    rows.append(("requirements moved to the callers", lambda rs, ss: asks(rs)))
    rows.append(("  required of callers outside (no call in the project)", lambda rs, ss: asks(rs, lambda a: a["calls"] == 0 and a.get("followed", True))))
    rows.append(("  not followed (too many units use the name)", lambda rs, ss: asks(rs, lambda a: not a.get("followed", True))))
    rows.append(("  calls in the project that are charged with one", lambda rs, ss: asks(rs, lambda a: a["calls"])))
    rows.append(("    of them proved to meet it", lambda rs, ss: asks(rs, lambda a: a["proved"])))
    rows.append(("    moved on", lambda rs, ss: asks(rs, lambda a: a["moved"])))
    rows.append(("    unknown, not tried or the caller not checked", lambda rs, ss: asks(rs, lambda a: a["unknown"] + a["not tried"] + a["unchecked"])))
    rows.append(("  met at every call, and every call is shown", lambda rs, ss: asks(rs, lambda a: a["calls"] > 0 and a["proved"] == a["calls"] and not a["open"])))
    rows.append(("seconds, all functions", lambda rs, ss: round(sum(r["seconds"] for r in rs))))
    rows.append(("  for the callers' checks, besides", lambda rs, ss: round(sum(r.get("border seconds", 0) for r in rs)) if has(rs) else "-"))
    rows.append(("  the slowest function", lambda rs, ss: round(max(r["seconds"] for r in rs), 1)))
    print(f"{'':56}" + "".join(f"{name:>10}" for name, _ in data))
    for what, f in rows:
        print(f"{what:56}" + "".join(f"{f(list(d.values()), [s for r in d.values() for s in r['sites']]):>10}" for _, d in data))
    if "--moves" in sys.argv:
        base_name, base = data[0]
        for name, d in data[1:]:
            c, ex = collections.Counter(), {}
            for fn in base:
                for x, y in zip(base[fn]["sites"], d.get(fn, {"sites": []})["sites"]):
                    k = state(x), state(y)
                    if k[0] != k[1]:
                        c[k] += 1
                        ex.setdefault(k, f"{fn}:{x['line']}  {x['text'][:50]}")
            print(f"\nper site, {base_name} -> {name}: {sum(c.values())} changed")
            for (a, b), v in sorted(c.items(), key=lambda kv: -kv[1]):
                print(f"  {v:4}  {a:22} -> {b:22}  e.g. {ex[a, b]}")


if __name__ == "__main__":
    main()
