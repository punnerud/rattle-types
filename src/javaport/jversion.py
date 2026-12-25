"""Parser-version check (task step 6): hash every method's tree on a fixed corpus with two parsers, and compare.

Java: javac 21 (JDK 21's jdk.compiler) against javac 27 (Homebrew OpenJDK 27), each on java.base of JDK 21's src.zip.
Two settings of javac 27: `--release 21` (the same language, another parser) and its default (language 27).
For each method two hashes: of the raw javac tree (positions left out), and of its checking tree
(shared/hashing.exact). The key of a result holds the language, the language version and the parser version.

Kotlin: only kotlin-compiler 2.5.0 is installed, so its hashes are a baseline (scratch/javaport/kt/hashes-2.5.0.jsonl
for the PSI trees, written by ktround.py; the checking-tree hashes are written here). Nothing to compare yet.

    python3 -m javaport.jversion java
    python3 -m javaport.jversion kotlin
"""
import collections
import hashlib
import json
import sys
import time
from pathlib import Path

from shared import hashing
from .jround import canon, first_difference, methods, strip
from .jvm_run import SCRATCH, dump_java

CORPUS = SCRATCH / "corpus" / "jdk21"
OUT = SCRATCH / "java" / "versions"
SETTINGS = [("javac21", 21, None), ("javac27-release21", 27, 21), ("javac27", 27, None)]


def run_java(name, jdk, release):
    from .jlower import functions
    files = sorted(CORPUS.rglob("*.java"))
    header, recs = dump_java(files, version=jdk, source=release, pos=False)
    language_version = str(release or jdk)
    rows, raw = [], {}
    for r in recs:
        if not r["ok"]:
            rows.append({"file": r["file"], "error": r["errors"][:1]})
            continue
        tree = strip(r["tree"])
        rel = str(Path(r["file"]).relative_to(CORPUS))
        lowered = {}
        try:
            for qn, m, f, _ in functions(tree):
                lowered.setdefault(id(m), f)
        except Exception as e:                       # the lowering never rejects; a crash is a bug to report
            rows.append({"file": rel, "lowering crash": str(e)[:200]})
        for qn, m in methods(tree):
            key = {"language": "java", "language version": language_version, "parser": header["parser"],
                   "file": rel, "method": qn}
            f = lowered.get(id(m))
            row = {**key, "raw": hashlib.sha256(canon(m).encode("utf-8", "surrogatepass")).hexdigest(),
                   "checking": hashing.exact(f) if f is not None else None}
            rows.append(row)
            raw[rel, qn] = m
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / f"{name}.jsonl", "w") as w:
        for row in rows:
            w.write(json.dumps(row) + "\n")
    return header, rows, raw


def compare():
    base_name = SETTINGS[0][0]
    t = time.time()
    runs = {}
    for name, jdk, release in SETTINGS:
        header, rows, raw = run_java(name, jdk, release)
        runs[name] = (header, {(r["file"], r["method"]): r for r in rows if "method" in r}, raw,
                      sum(1 for r in rows if "error" in r), sum(1 for r in rows if "lowering crash" in r))
    out = {"corpus": str(CORPUS), "seconds": None, "settings": {}}
    h0, base, raw0, _, _ = runs[base_name]
    for name, (h, got, raw, errors, crashes) in runs.items():
        if name == base_name:
            out["settings"][name] = {"parser": h, "methods": len(got), "parse errors": errors, "lowering crashes": crashes}
            continue
        raw_diff = [k for k in base if k in got and base[k]["raw"] != got[k]["raw"]]
        chk_diff = [k for k in base if k in got and base[k]["checking"] != got[k]["checking"]]
        why = collections.Counter()
        for k in raw_diff:
            d = first_difference(raw0[k], raw[k])
            path = d[0] if d else "?"
            field = path.split(".")[-1].split("[")[0]
            why[f"{d[1] if d else '?'} . {field}"] += 1
        out["settings"][name] = {
            "parser": h, "methods": len(got), "parse errors": errors, "lowering crashes": crashes,
            "only in one": len(set(base) ^ set(got)),
            "raw tree differs": len(raw_diff), "raw: where (node kind . field)": why.most_common(10),
            "checking tree differs": len(chk_diff), "checking examples": chk_diff[:5]}
    out["seconds"] = round(time.time() - t, 1)
    return out


def kotlin_baseline():
    from .klower import kotlin_functions
    from .ktdump import dump
    corpus = SCRATCH / "corpus" / "kt"
    files = sorted(corpus.rglob("*.kt"))
    header, recs = dump(files)
    rows, crashes = [], 0
    for r in recs:
        if not r.get("ok"):
            continue
        try:
            for name, f, _ in kotlin_functions(r["tree"]):
                rows.append({"language": "kotlin", "language version": "2.5", "parser": header.get("parser"),
                             "file": str(Path(r["file"]).relative_to(corpus.resolve())) if r["file"].startswith(str(corpus.resolve())) else r["file"],
                             "function": name, "checking": hashing.exact(f)})
        except Exception:
            crashes += 1
    OUT.mkdir(parents=True, exist_ok=True)
    with open(SCRATCH / "kt" / "checking-hashes-2.5.0.jsonl", "w") as w:
        for row in rows:
            w.write(json.dumps(row) + "\n")
    return {"parser": header, "functions": len(rows), "lowering crashes": crashes,
            "note": "only kotlin-compiler 2.5.0 is installed: a baseline, nothing to compare"}


def main():
    got = compare() if sys.argv[1:2] == ["java"] else kotlin_baseline()
    json.dump(got, sys.stdout, indent=1, default=str)
    print()


if __name__ == "__main__":
    main()
