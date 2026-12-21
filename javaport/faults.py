"""Planted faults (task step 8, DESIGN.md section 13 acceptance 4): each fault goes into one rule of the adapter, and
some check must then fail. The run first checks that every check passes with nothing planted, at the same reduced
size; a check that fails anyway would seem to catch every fault.

Checks:
  harness-java, harness-kotlin   edge cases and random programs, the lowered tree against the JVM (harness.py)
  rules                          the stated rules: the kind each declared parameter gets (null), the Language fields
  roundtrip-java                 source -> javac tree -> printed source -> javac tree (jround.py), first files of java.base
  roundtrip-kotlin               the same for Kotlin (ktprint.py), first files of the stdlib

    python3 -m javaport.faults
"""
import json
import random
import sys
import time

from .planted import ACTIVE

FAULTS = [  # (name, where it goes, what it breaks)
    ("floor for trunc", "jlower, klower", "/ and % lowered as floordiv and floormod"),
    ("unbounded", "jlower, klower", "a wrapping int treated as unbounded: no Wrap"),
    ("unmasked shift", "jlower, klower", "the shift count not masked by the width"),
    ("ushr as shr", "jlower, klower", ">>> and ushr lowered as an arithmetic shift"),
    ("no narrowing", "jlower", "x op= e without the cast to x's own type (byte, short, char)"),
    ("char signed", "jlower", "char wrapped as a signed 16-bit number"),
    ("closed as until", "klower", "a..b lowered as a until b"),
    ("downTo off by one", "klower", "a downTo b stops one early"),
    ("nullable as non-null", "klower", "a Kotlin T? parameter given the kind of T"),
    ("negative index", "evaluate (Language index)", "an index counted from the end when negative, as in Python"),
    ("value first", "jlower, klower, evaluate", "a[i] = e evaluates e before a and i (Python's order): the index is not "
                    "moved into a temporary, and the evaluator stores in Python's order"),
    ("cut casts", "jprint", "the Java printer drops every cast"),
    ("kotlin cut casts", "ktprint", "the Kotlin printer drops every `as`"),
]

RULE_SNIPPETS_JAVA = "class R { static int f(int a, long b, boolean c, int[] xs, String s, Integer boxed) { return a; } }\n"
RULE_SNIPPETS_KOTLIN = "fun f(a: Int, b: Long?, c: Boolean, xs: IntArray, ys: IntArray?, s: String, t: String?): Int = a\n"
EXPECT_JAVA = {"a": "int", "b": "int", "c": "bool", "xs": None, "s": None, "boxed": None}
EXPECT_KOTLIN = {"a": "int", "b": None, "c": "bool", "xs": "list", "ys": None, "s": "text", "t": None}


def check_rules():
    from .jlower import functions
    from .jvm_run import SCRATCH, dump_java
    from .klower import kotlin_functions
    from .ktdump import dump
    from .rules import language
    work = SCRATCH / "faults"
    work.mkdir(parents=True, exist_ok=True)
    (work / "R.java").write_text(RULE_SNIPPETS_JAVA)
    (work / "r.kt").write_text(RULE_SNIPPETS_KOTLIN)
    problems = []
    _, recs = dump_java([work / "R.java"])
    f = functions(next(iter(recs))["tree"])[0][2]
    got = {p[0]: p[1] for p in f.params}
    if got != EXPECT_JAVA:
        problems.append(f"java parameter kinds {got}")
    _, recs = dump([work / "r.kt"])
    f = kotlin_functions(recs[0]["tree"])[0][1]
    got = {p[0]: p[1] for p in f.params}
    if got != EXPECT_KOTLIN:
        problems.append(f"kotlin parameter kinds {got}")
    for name in ("java", "kotlin"):
        L = language(name, "x")
        if (L.ints, L.index, L.bool_is_int, L.text_mod, L.errors["shift"]) != ("wrap", "from_start", False, "error", None):
            problems.append(f"{name}: Language fields {L}")
    return problems


def check_harness(lang, size):
    from .harness import EDGE, Gen, check, fix_aug
    r = random.Random(2)
    g = Gen(r)
    programs = [fix_aug(g.program()) for _ in range(size)]
    inputs = [[g.args() for _ in range(4)] for _ in programs]
    got = check(lang, EDGE, programs, inputs)
    st = got["stats"]
    bad = st.get("disagree", 0) + st.get("model stuck", 0)
    return [f"{bad} of {st['runs']} runs disagree; first: {got['disagreements'][:1]}"] if bad else []


def check_roundtrip_java(limit, cut):
    from .jround import run
    got = run(__import__("javaport.jround", fromlist=["CORPUS"]).CORPUS, limit, cut_casts=cut)
    st = got["stats"]
    return [] if st.get("files round trip", 0) == st["files"] else [f"{st['files'] - st.get('files round trip', 0)} files differ: {got['reasons'][:2]}"]


def check_roundtrip_kotlin(limit, fault):
    from .jvm_run import SCRATCH
    from .ktdump import dump, strip
    from .ktprint import render
    files = sorted((SCRATCH / "corpus" / "kt").rglob("*.kt"))[:limit]
    _, recs = dump(files)
    out = SCRATCH / "faults" / "kt"
    out.mkdir(parents=True, exist_ok=True)
    printed, trees = [], []
    for i, r in enumerate(recs):
        p = out / f"f{i}.kt"
        p.write_text(render(r["tree"], fault), encoding="utf-8")
        printed.append(p)
        trees.append(strip(r["tree"]))
    _, again = dump(printed)
    differ = sum(1 for a, b in zip(trees, again) if strip(b["tree"]) != a)
    return [f"{differ} of {len(trees)} files differ"] if differ else []


def all_checks(fault=None):
    """{check: problems} with this fault planted (None: nothing)."""
    ACTIVE.clear()
    if fault:
        ACTIVE.add(fault)
    try:
        out = {"rules": check_rules(),
               "harness-java": check_harness("java", 40),
               "harness-kotlin": check_harness("kotlin", 40),
               "roundtrip-java": check_roundtrip_java(60, fault == "cut casts"),
               "roundtrip-kotlin": check_roundtrip_kotlin(40, "dropcast" if fault == "kotlin cut casts" else None)}
    finally:
        ACTIVE.clear()
    return out


def main():
    t = time.time()
    clean = all_checks(None)
    report = {"nothing planted": clean, "faults": []}
    if any(clean.values()):
        report["stopped"] = "a check fails with nothing planted"
    else:
        for name, where, what in FAULTS:
            got = all_checks(name)
            caught = [k for k, v in got.items() if v]
            report["faults"].append({"fault": name, "where": where, "what": what, "caught by": caught,
                                     "first problem": next((v[0] for v in got.values() if v), None)})
    report["caught"] = sum(1 for f in report["faults"] if f["caught by"])
    report["planted"] = len(report["faults"])
    report["seconds"] = round(time.time() - t, 1)
    json.dump(report, sys.stdout, indent=1, default=str)
    print()


if __name__ == "__main__":
    main()
