"""Lowering coverage on a corpus: how much of each method becomes the checking tree, what is Unknown and why, and
which sites need a change in shared.

    python3 -m javaport.coverage java [folder]       (default: java.base of JDK 21's src.zip, unpacked in scratch)
    python3 -m javaport.coverage kotlin [folder]     (default: the Kotlin stdlib sources)
"""
import collections
import json
import sys
import time
import traceback
from pathlib import Path

from shared import tree as T
from .jvm_run import SCRATCH
from .proposed import Wrap


def measure(fn, header):
    """fn: iterator of (name, checking tree, report)."""
    c = collections.Counter()
    why, shared_sites, crashes = collections.Counter(), collections.Counter(), []
    for item in fn:
        if isinstance(item, Exception):
            crashes.append(str(item)[:200])
            continue
        name, f, report = item
        c["functions"] += 1
        nodes = list(T.walk(f.body))
        c["nodes"] += len(nodes)
        unknown = [n for n in nodes if isinstance(n, (T.Unknown, T.UnknownStmt))]
        c["unknown nodes"] += len(unknown)
        for n in unknown:
            why[n.why] += 1
        need = set()
        for n in nodes:
            if isinstance(n, Wrap):
                shared_sites["Wrap: fixed-width integer"] += 1
                need.add("wrap")
            elif isinstance(n, T.Op) and n.op in ("truncdiv", "truncmod"):
                shared_sites[f"{n.op}: division toward zero"] += 1
                need.add(n.op)
            elif isinstance(n, T.Item):
                shared_sites["Item: index from the start (Language.index = from_start)"] += 1
                need.add("index")
            if isinstance(n, T.Op) and n.op in ("truncdiv", "truncmod", "floordiv", "floormod"):
                c["division sites"] += 1
            if isinstance(n, T.Item):
                c["index sites"] += 1
            if isinstance(n, T.Op) and n.op in ("shl", "ashr"):
                c["shift sites (masked: never fail)"] += 1
        if not unknown:
            c["functions with no Unknown"] += 1
            if not need:
                c["functions shared can check today (no Unknown, no new rule)"] += 1
            else:
                c["functions with no Unknown that need the shared change"] += 1
        if need:
            c["functions that need the shared change"] += 1
    c["crashes"] = len(crashes)
    return {"parser": header, "counts": dict(c),
            "unknown share of nodes": round(c["unknown nodes"] / max(1, c["nodes"]), 4),
            "unknown reasons": why.most_common(25), "needs shared change": shared_sites.most_common(),
            "crashes": crashes[:10]}


def java_items(folder):
    from .jvm_run import dump_java
    from .jlower import functions
    files = sorted(Path(folder).rglob("*.java"))
    header, recs = dump_java(files)

    def it():
        for r in recs:
            if not r["ok"]:
                continue
            try:
                for name, m, f, report in functions(r["tree"]):
                    yield name, f, report
            except Exception as e:
                yield RuntimeError(f"{r['file']}: {traceback.format_exc(limit=3)}")
    return header, it()


def kotlin_items(folder):
    from .klower import kotlin_functions
    from .ktdump import dump
    files = sorted(Path(folder).rglob("*.kt"))
    header, recs = dump(files)

    def it():
        for r in recs:
            if not r.get("ok"):
                continue
            try:
                for name, f, report in kotlin_functions(r["tree"]):
                    yield name, f, report
            except Exception:
                yield RuntimeError(f"{r['file']}: {traceback.format_exc(limit=3)}")
    return header, it()


def main():
    lang = sys.argv[1]
    t = time.time()
    if lang == "java":
        folder = sys.argv[2] if len(sys.argv) > 2 else SCRATCH / "corpus" / "jdk21"
        header, items = java_items(folder)
    else:
        folder = sys.argv[2] if len(sys.argv) > 2 else SCRATCH / "corpus" / "kt"
        header, items = kotlin_items(folder)
    got = measure(items, header)
    got["seconds"] = round(time.time() - t, 1)
    json.dump(got, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
