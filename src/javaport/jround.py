"""Round trip for Java (DESIGN.md section 13, acceptance 1): source -> javac tree -> printed source -> javac tree.

The two trees must be equal, positions left out. Text need not be equal: comments and layout are not in the tree.
Counted per file and per method (constructors and initializer blocks are not methods here; lambdas are inside theirs).

    python3 -m javaport.jround [--faults cut_casts] [--limit N] [corpus folder]
"""
import argparse
import collections
import hashlib
import json
import sys
import time
from pathlib import Path

from .jprint import Cannot, Printer
from .jvm_run import SCRATCH, dump_java

CORPUS = SCRATCH / "corpus" / "jdk21"


def strip(x):
    """The tree without positions."""
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k != "@"}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def canon(x):
    return json.dumps(strip(x), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(x):
    return hashlib.sha256(canon(x).encode("utf-8", "surrogatepass")).hexdigest()


def methods(tree):
    """The METHOD nodes in the order of the source, with a name: class path, name, ordinal."""
    out = []

    def walk(x, path):
        if isinstance(x, dict):
            k = x.get("k")
            if k in ("CLASS", "INTERFACE", "ENUM", "RECORD", "ANNOTATION_TYPE"):
                path = path + (x.get("simpleName") or "<anon>",)
            if k == "METHOD":
                out.append((".".join(path) + "." + x["name"], x))
            for key in sorted(x):
                walk(x[key], path)
        elif isinstance(x, list):
            for v in x:
                walk(v, path)
    walk(tree, ())
    seen = collections.Counter()
    named = []
    for name, m in out:
        seen[name] += 1
        named.append((f"{name}#{seen[name]}", m))
    return named


def first_difference(a, b, path="tree"):
    """Where two stripped trees first differ, and the kind of node there."""
    if type(a) is not type(b):
        return path, "type"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}.{k}", a.get("k")
            if a[k] != b[k]:
                got = first_difference(a[k], b[k], f"{path}.{k}")
                kind = got[1] if got[1] not in (None, "type") else a.get("k")
                return got[0], kind if got[1] != "type" else a.get("k")
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}[len]", "list length"
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return first_difference(x, y, f"{path}[{i}]")
        return None
    return (path, "value") if a != b else None


def run(folder, limit=None, cut_casts=False, out_dir=None, version=21):
    files = sorted(Path(folder).rglob("*.java"))[:limit]
    out_dir = Path(out_dir or SCRATCH / "java" / ("rt-fault" if cut_casts else "rt"))
    t0 = time.time()
    header, recs = dump_java(files, version=version, pos=False)
    first, printed, reasons = {}, [], collections.Counter()
    stats = collections.Counter()
    for r in recs:
        stats["files"] += 1
        if not r["ok"]:
            stats["parse errors"] += 1
            reasons["the original does not parse: " + (r["errors"][0][:60] if r["errors"] else "")] += 1
            continue
        tree = strip(r["tree"])
        ms = methods(tree)
        stats["methods"] += len(ms)
        try:
            text = Printer(cut_casts).unit(tree)
        except Cannot as e:
            stats["printer refused"] += 1
            reasons[f"printer: {e}"] += 1
            stats["methods in refused files"] += len(ms)
            continue
        rel = Path(r["file"]).relative_to(folder)
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8", errors="surrogatepass")
        first[str(dest)] = (r["file"], tree, ms)
        printed.append(dest)
    t1 = time.time()
    _, recs = dump_java(printed, version=version, pos=False)
    failed = []
    for r in recs:
        src, tree, ms = first[r["file"]]
        if not r["ok"]:
            stats["printed file does not parse"] += 1
            reasons["reparse error: " + (r["errors"][0].split(":", 1)[1][:70] if r["errors"] else "")] += 1
            failed.append((src, "reparse error", r["errors"][:2]))
            continue
        again = strip(r["tree"])
        back = dict(methods(again))
        same_methods = sum(1 for name, m in ms if back.get(name) == m)
        stats["methods round trip"] += same_methods
        if again == tree:
            stats["files round trip"] += 1
        else:
            where = first_difference(tree, again)
            reasons[f"tree differs at a {where[1]}"] += 1
            failed.append((src, where))
    t2 = time.time()
    return {"parser": header, "stats": dict(stats), "reasons": reasons.most_common(), "failed": failed[:40],
            "seconds": {"dump and print": round(t1 - t0, 1), "reparse and compare": round(t2 - t1, 1)}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", nargs="?", default=str(CORPUS))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--faults", choices=["cut_casts"])
    ap.add_argument("--jdk", type=int, default=21)
    a = ap.parse_args()
    got = run(a.folder, a.limit, a.faults == "cut_casts", version=a.jdk)
    json.dump(got, sys.stdout, indent=1, default=str)
    print()


if __name__ == "__main__":
    main()
