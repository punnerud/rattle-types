"""Round trip for Kotlin: source -> PSI JSON -> printed source -> reparse, which must give the same tree (newline flags
aside). DESIGN.md section 13, acceptance 1; the text need not be the same byte for byte. Also writes the hash of each
function's tree, the baseline for a later parser version.

    python3 -m javaport.ktround [--limit N]    # the Kotlin stdlib sources; parse only, nothing is run

Output in scratch/javaport/kt/: round.json (counts and reasons), round-fail.jsonl (one line per failing file),
hashes-2.5.0.jsonl (one line per function).
"""
import argparse
import hashlib
import json
import time
import zipfile
from collections import Counter
from pathlib import Path

from .ktdump import KOTLIN, ROOT, dump, strip
from .ktprint import FAULTS, render

SCRATCH = ROOT / "scratch" / "javaport"
CORPUS = SCRATCH / "corpus" / "kt"
OUT = SCRATCH / "kt"
PRINTED = OUT / "printed"
JAR = KOTLIN / "lib" / "kotlin-stdlib-sources.jar"
DECLS = {"CLASS", "OBJECT_DECLARATION"}


def unpack(everything=False):
    """The .kt files of the stdlib sources (and with everything, of all other source jars of the compiler's lib
    folder, under corpus/kt-extra/), unpacked once. Parse only."""
    jars = [(JAR, CORPUS)]
    if everything:
        jars += [(j, SCRATCH / "corpus" / "kt-extra" / j.stem) for j in sorted(JAR.parent.glob("*-sources.jar")) if j != JAR]
    files = []
    for jar, to in jars:
        if not to.exists():
            to.mkdir(parents=True)
            with zipfile.ZipFile(jar) as z:
                for n in z.namelist():
                    if n.endswith(".kt") and ".." not in n and not n.startswith("/"):
                        z.extract(n, to)
        files += sorted(to.rglob("*.kt"))
    return files


def name_of(node):
    for c in node.get("c", ()):
        if c["t"] == "IDENTIFIER":
            return c["x"]
    return "<anonymous>"


def functions(node, scope=()):
    """(qualified name, node) of every FUNCTION, nested ones too, in source order."""
    if "c" not in node:
        return
    if node["t"] == "FUNCTION":
        scope = (*scope, name_of(node))
        yield ".".join(scope), node
    elif node["t"] in DECLS:
        scope = (*scope, name_of(node))
    elif node["t"] == "PACKAGE_DIRECTIVE":
        return
    for c in node["c"]:
        yield from functions(c, scope)


def leaves(node):
    if "c" in node:
        for c in node["c"]:
            yield from leaves(c)
    else:
        yield node["x"]


def package(tree):
    for c in tree.get("c", ()):
        if c["t"] == "PACKAGE_DIRECTIVE":
            return "".join(list(leaves(c))[1:])
    return ""


def canon(node):
    return json.dumps(strip(node), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def first_difference(a, b, path=()):
    """Where two stripped trees first differ, as a path of element types and what differs."""
    if a.get("t") != b.get("t"):
        return path, f"{a.get('t')} became {b.get('t')}"
    if ("c" in a) != ("c" in b):
        return path, "leaf against composite"
    if "c" not in a:
        return (path, f"token {a['x']!r} became {b['x']!r}") if a["x"] != b["x"] else None
    for x, y in zip(a["c"], b["c"]):
        d = first_difference(x, y, (*path, a["t"]))
        if d:
            return d
    if len(a["c"]) != len(b["c"]):
        return (*path, a["t"]), f"{len(a['c'])} children became {len(b['c'])}"
    return None


def reason(orig, back):
    if back is None or back.get("tree") is None:
        return "reparse failed: " + str(back and back.get("error"))[:80]
    d = first_difference(strip(orig["tree"]), strip(back["tree"]))
    if d is None:
        return None
    path, what = d
    tail = "/".join(path[-3:])
    if back["errors"] and not orig["errors"]:
        return f"printed text does not parse: {back['errors'][0].split(' at ')[0]} ({tail})"
    return f"{what} under {tail}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--all", action="store_true", help="also the other source jars of the compiler (reflect, stdlib-js, ..)")
    ap.add_argument("--fault", choices=FAULTS, help="plant a fault in the printer; the round trip must then fail")
    a = ap.parse_args()
    files = unpack(a.all)
    if a.limit:
        files = files[:a.limit]
    t0 = time.time()
    head, first = dump(files)
    t1 = time.time()
    global OUT, PRINTED
    if a.fault or a.all:
        OUT = OUT / (f"fault-{a.fault}" if a.fault else "all")
        PRINTED = OUT / "printed"
    PRINTED.mkdir(parents=True, exist_ok=True)
    printed = []
    for f, r in zip(files, first):
        p = PRINTED / f.relative_to(SCRATCH / "corpus")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render(r["tree"], a.fault) if r["tree"] else "", encoding="utf-8")
        printed.append(p)
    t2 = time.time()
    _, second = dump(printed)
    t3 = time.time()

    n = Counter()
    reasons, freasons = Counter(), Counter()
    key = {"language": "kotlin", "language_version": head["language_version"], "parser": head["parser"]}
    with open(OUT / "round-fail.jsonl", "w") as fail, open(OUT / f"hashes-{head['parser'].split()[1]}.jsonl", "w") as hashes:
        for f, r, b in zip(files, first, second):
            rel = str(f.relative_to(SCRATCH / "corpus"))
            n["files"] += 1
            if not r["ok"]:
                n["files with parse errors in the original"] += 1
            if r["tree"] is None:
                n["files the dumper could not read"] += 1
                continue
            why = reason(r, b)
            n["files round-trip" if why is None else "files fail"] += 1
            if why:
                reasons[why.split(" under ")[0] if why.startswith("token") else why] += 1
                fail.write(json.dumps({"file": rel, "why": why}) + "\n")
            fa = list(functions(r["tree"]))
            fb = list(functions(b["tree"])) if b and b.get("tree") else []
            pkg = package(r["tree"])
            seen = Counter()
            for i, (q, fn) in enumerate(fa):
                n["functions"] += 1
                same = i < len(fb) and len(fa) == len(fb) and canon(fn) == canon(fb[i][1])
                n["functions round-trip" if same else "functions fail"] += 1
                if not same:
                    d = first_difference(strip(fn), strip(fb[i][1])) if i < len(fb) else ((), "missing after the reparse")
                    freasons[(d[1].split(" became ")[0] if d else "a neighbour differs") ] += 1
                qn = f"{pkg}.{q}" if pkg else q
                seen[qn] += 1
                hashes.write(json.dumps({"key": {**key, "file": rel, "name": qn, "ordinal": seen[qn]},
                                         "hash": hashlib.sha256(canon(fn).encode()).hexdigest()}) + "\n")
    out = {"parser": head, "counts": dict(n), "file failure reasons": reasons.most_common(30),
           "function failure reasons": freasons.most_common(30),
           "seconds": {"dump": round(t1 - t0, 1), "print": round(t2 - t1, 1), "reparse": round(t3 - t2, 1)}}
    (OUT / "round.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
