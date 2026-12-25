"""Planted faults (task step 8, DESIGN.md section 13 acceptance 4): each fault goes into one rule of the adapter, and
some check must then fail. The run first checks that every check passes with nothing planted, at the same reduced
size; a check that fails anyway would seem to catch every fault.

Checks:
  harness-java, harness-kotlin   edge cases and random programs, the lowered tree against the JVM (harness.py)
  harness-calls                  random programs with calls between units and objects, lowered from javac's attributed
                                 tree (resolve.py), against the JVM
  resolved                       what the attributed lowering resolves and what it refuses, by name, on fixed snippets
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
    ("virtual as final", "resolve", "a virtual call that a subclass may override resolved to its static target"),
    ("int result as long", "jlower (Attributed)", "the result of a call that returns int taken as a long: no wrap at 32 bits"),
    ("reference == as value", "jlower (Attributed)", "== on two references lowered as equality of their values"),
    ("wrong overload", "jlower (Attributed)", "a call bound to another method of the same class, name and arity"),
    ("no field initializers", "jlower (Attributed)", "a constructor without the field initializers that javac puts into it"),
    ("no field defaults", "resolve", "a new object whose fields do not start at 0, false and null"),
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


def check_harness_calls(size):
    from .harness import call_programs, check_calls
    got = check_calls(*call_programs(size, 6, 7))
    st = got["stats"]
    bad = st.get("disagree", 0) + st.get("model stuck", 0)
    return [f"{bad} of {st['runs']} runs disagree; first: {got['disagreements'][:1]}"] if bad else []


RESOLVED = """
class S { int v(int k) { return k; } static int count; }
final class F extends S { final int x; F(int x) { this.x = x; } int own() { return x; } }
interface I { int i(); }
class R {
    static int st(int a) { return a; }
    private int pr(int a) { return a; }
    final int fi(int a) { return a; }
    int vi(int a) { return a; }
    int calls(S s, F f, I i, String t) { return st(1) + pr(2) + fi(3) + vi(4) + s.v(5) + f.v(6) + f.own() + i.i() + t.length() + t.hashCode(); }
    Object make(int a) { return new F(a); }
    boolean refs(Object a, Object b, int[] xs, String s, String t, Integer p, Integer q, int n) {
        boolean r = a == b; r = xs == null; r = s == t; r = p == q; r = p == n; r = s == null; return n == 3;
    }
    Object box(int a) { return a; }
    int unbox(Integer a) { return a; }
    String text(String s, char c, int n) { return s + n + c; }
    int field(F f) { return f.x + S.count + Integer.MAX_VALUE; }
}
"""
EXPECT_RESOLVED = {
    "calls": (["R:st(int)", "R:pr(int)", "R:fi(int)", "S:v(int)", "F:own()", "java.lang.String:hashCode()"],
              {"virtual call: a subclass may override the method, so the call has no single target": 2,
               "call of an interface or abstract method: it has no single target": 1}),
    "make": (["F:<new>(int)"], {}),
    "refs": ([], {"== on a String or a boxed value: identity, which depends on interning and the box cache": 2,
                  "== between a primitive and a box (unboxing: the value of a box, which may be null)": 1}),
    "box": ([], {"boxing: a primitive value becomes an object (a new one, or one from the box cache)": 1}),
    "unbox": ([], {"unboxing: the value of a box, which may be null": 1}),
    "text": ([], {"string concatenation with a char or boolean: its text is not the number's": 1}),
    "field": ([], {"a static field of another class: the read may run that class's static initializer": 1}),
}


def check_resolved():
    """The table of javaport/resolve.py on fixed snippets: which calls become a Call of which unit, and what is
    refused, with the reason by name. Also: reference == is `same`, primitive == is `eq`."""
    import collections
    from shared import tree as T
    from . import resolve
    from .jvm_run import SCRATCH
    work = SCRATCH / "faults"
    work.mkdir(parents=True, exist_ok=True)
    (work / "Res.java").write_text(RESOLVED)
    project, recs = resolve.project_of([work / "Res.java"])
    problems = [str(r["errors"]) for r in recs if not r["ok"]]
    for name, (calls, refused) in EXPECT_RESOLVED.items():
        fn = next(u for u in project.methods if u.startswith(f"R:{name}("))
        f = project.tree(fn)
        got_calls = [x.fn for x in T.walk(f.body) if isinstance(x, T.Call)]
        got_refused = dict(collections.Counter(x.why for x in T.walk(f.body) if isinstance(x, T.Unknown)))
        if sorted(got_calls) != sorted(calls) or got_refused != refused:
            problems.append(f"{name}: calls {got_calls}, refused {got_refused}")
    ops = [x.ops[0] for x in T.walk(project.tree(next(u for u in project.methods if u.startswith("R:refs("))).body) if isinstance(x, T.Cmp)]
    if ops != ["same", "same", "same", "eq"]:
        problems.append(f"refs: comparisons {ops}")
    return problems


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
               "harness-calls": check_harness_calls(60),
               "resolved": check_resolved(),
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
