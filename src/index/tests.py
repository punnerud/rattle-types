"""Tests of the lookup index, with planted faults that must be caught.

    taskpolicy -b python3 -I index/run.py test

Builds a small index (the samples and two packages of the standard library) in scratch/index2/test/.
"""
import ast
import copy
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import time

from . import build as B
from . import coretree as C
from . import features as X
from . import files as F
from . import query as Q
from . import store as S
from . import validate as V
from . import verify as W

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(HOME, "scratch", "index2", "test")
STDLIB = sysconfig.get_paths()["stdlib"]
FAILS = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        FAILS.append(what)


def raises(f, kind=AssertionError):
    try:
        f()
    except kind as e:
        return str(e) or True
    return False


def fn(src, name=None):
    fns = X.functions(X.parse(src))
    return next(f for q, f in fns if name is None or q == name)


def one(src, name=None):
    return Q.one(src.encode() if isinstance(src, str) else src, name)


# ---------------------------------------------------------------- hashes over Python's ast (features.py, kept)

def test_hashes():
    a = fn("def f(a, b):\n    x = a + b\n    return x * 2\n")
    b = fn("def f(p, q):\n    y = p + q\n    return y * 2\n")
    c = fn("def g(p, q):\n    y = p + q\n    return y * 2\n")
    ok(X.shape_hash(a) == X.shape_hash(b) and X.exact_hash(a) != X.exact_hash(b),
       "ast: a pure rename of locals: same shape hash, different exact hash")
    ok(X.shape_hash(b) == X.shape_hash(c) and X.exact_hash(b) != X.exact_hash(c),
       "ast: a renamed function: same shape hash, different exact hash")
    d = fn("def f(a, b):\n    return a - b\n")
    e = fn("def f(a, b):\n    return b - a\n")
    ok(X.shape_hash(d) != X.shape_hash(e) and X.exact_hash(d) != X.exact_hash(e), "ast: a-b and b-a differ in shape hash")
    ok(X.features(d) != X.features(e), "ast: a-b and b-a differ in their numbered features")
    f = fn('def f(a, b):\n    "doc"\n    # note\n    return (a -\n            b)\n')
    ok(X.exact_hash(f) == X.exact_hash(d), "ast: docstring, comments and layout do not change the exact hash")
    g = fn("def f(a, b):\n    return a - 1\n")
    h = fn("def f(a, b):\n    return a - 2\n")
    ok(X.exact_hash(g) != X.exact_hash(h) and X.shape_hash(g) != X.shape_hash(h), "ast: a changed constant changes both hashes")
    i = fn("def f(a, b):\n    return a - b\n")
    i.type_params = []                                       # a field that older Pythons do not have
    ok(X.exact_hash(i) == X.exact_hash(d), "ast: an empty field is left out of the text (new Python versions add such fields)")


# ---------------------------------------------------------------- the core-tree hash (the key of the index)

SCALE = "def scale(x):\n    return x // N\n"


def test_core():
    a = one("def f(a, b):\n    x = a + b\n    return x * 2\n")
    b = one("def f(p, q):\n    y = p + q\n    return y * 2\n")
    c = one("def g(p, q):\n    y = p + q\n    return y * 2\n")
    ok(a["shape"] == b["shape"] and a["hash"] != b["hash"], "core: a pure rename of locals: same shape hash, different hash")
    ok(b["shape"] == c["shape"] and b["hash"] != c["hash"], "core: a renamed function: same shape hash, different hash")
    d = one("def f(a, b):\n    return a - b\n")
    e = one("def f(a, b):\n    return b - a\n")
    ok(d["shape"] != e["shape"] and d["hash"] != e["hash"], "core: a-b and b-a differ in shape hash")
    ok(d["feats"] != e["feats"], "core: a-b and b-a differ in their numbered features")
    f = one('def f(a, b):\n    "doc"\n    # note\n    return (a -\n            b)\n')
    ok(f["hash"] == d["hash"] and f["anchor"] != d["anchor"],
       "core: docstring, comments and layout do not change the hash (the anchor, over the text, does change)")
    g = one("def f(a, b):\n    return a - 1\n")
    h = one("def f(a, b):\n    return a - 2\n")
    ok(g["hash"] != h["hash"] and g["shape"] != h["shape"], "core: a changed constant changes both hashes")
    n4, n0 = one("N = 4\n" + SCALE, "scale"), one("N = 0\n" + SCALE, "scale")
    ok(n4["hash"] != n0["hash"] and n4["anchor"] == n0["anchor"],
       "core: a module-level constant that the function reads is part of its hash (the function's own text, and anchor, are the same)")
    ok(X.exact_hash(n4["def"]) == X.exact_hash(n0["def"]),
       "      (the raw ast hash of those two is the same: it does not see the module)")
    other = one("N = 4\nM = 1\n" + SCALE, "scale")
    ok(other["hash"] == n4["hash"], "core: a constant that the function does not read is not part of its hash")
    glob = one("N = 4\ndef bump():\n    global N\n    N += 1\n" + SCALE, "scale")
    ok(glob["hash"] != n4["hash"], "core: a `global` elsewhere in the file that rebinds a name the function reads changes its hash")
    nested = Q.one(b"def outer(a):\n    def inner(b):\n        return a + b\n    return inner\n", "outer.<locals>.inner")
    ok(nested["unit"] is False and one("def outer(a):\n    return a\n")["unit"] is True,
       "core: a function inside a function is indexed, and marked as not a unit of the checker")


CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from index import build as B, features as X
rows, asts = [], []
for p in sys.argv[2:]:
    src = open(p, "rb").read()
    e = B.file_entry(src, p, "x")
    st = B.State([e])
    rows += [[r["qualname"], r["hash"].hex(), r["shape"].hex(), r["anchor"].hex(), [h.hex() for h in r["fp"]],
              sorted((h.hex(), g) for h, g in r["feats"].items())] for r in e["fns"]]
    asts += [X.exact_hash(f).hex() for _, f in X.functions(X.parse(src))]
print(json.dumps({"seed_probe": hash("seed probe"), "version": sys.version.split()[0], "rows": rows, "asts": asts}))
"""


def test_seeds():
    files = sorted(os.path.join(HOME, "samples", f) for f in os.listdir(os.path.join(HOME, "samples")) if f.endswith(".py"))
    files += [os.path.join(STDLIB, *p.split("/")) for p in ("textwrap.py", "json/decoder.py", "heapq.py", "statistics.py", "zipfile/__init__.py")]

    def child(exe, seed):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONDONTWRITEBYTECODE": "1"}
        # -I would imply -E, which ignores PYTHONHASHSEED; -P -s keep the path safe and let the seed through
        r = subprocess.run([exe, "-P", "-s", "-c", CHILD, HOME, *files], env=env, capture_output=True, check=True)
        return json.loads(r.stdout)
    outs = [child(sys.executable, seed) for seed in ("0", "1", "4242")]
    ok(len({o["seed_probe"] for o in outs}) == 3, "the three child processes really had different hash seeds")
    ok(all(o["rows"] == outs[0]["rows"] for o in outs), f"core-tree hashes, shapes, anchors, features and fingerprints "
       f"equal under 3 hash seeds ({len(outs[0]['rows'])} functions)")
    here = os.path.dirname(os.path.realpath(sys.executable))
    others = [p for p in (f"/opt/homebrew/bin/python3.{m}" for m in (12, 13, 14, 15))
              if os.path.exists(p) and os.path.realpath(p) != os.path.realpath(sys.executable)]
    got = [child(p, "7") for p in others]
    vs = sorted({o["version"] for o in got} | {outs[0]["version"]})
    ok(len(vs) >= 2 and all(o["rows"] == outs[0]["rows"] for o in got),
       f"the same core-tree hashes, features and fingerprints on Python {', '.join(vs)}"
       + ("" if len(vs) >= 2 else " -- NO OTHER PYTHON FOUND, not tested"))
    drift = [o["version"] for o in got if o["asts"] != outs[0]["asts"]]
    print(f"      (the raw ast hash of the same files differs from this Python's on: {', '.join(drift) or 'none of them'})")


# ---------------------------------------------------------------- a small build

def head_commit():
    try:
        r = subprocess.run(["git", "-C", HOME, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
        return r.stdout.strip()
    except Exception:
        return None


def sources():
    return [{"repo": "https://github.com/punnerud/rattle-types", "ref": None, "commit": head_commit(), "prefix": "src/samples/",
             "derived": "the commit that was checked out when the index was built; the files were not compared with it"},
            B.cpython_pointer(STDLIB)]


def corpus():
    files = B.scan(os.path.join(HOME, "samples"), "3.15", 0)
    for p in ("json", "email"):
        files += B.scan(os.path.join(STDLIB, p), "3.15", 1, prefix=p + "/")
    return files


def legacy_row():
    """A row as the first version of this index stored it: keyed on the hash over Python's raw ast."""
    d = one("N = 4\n" + SCALE, "scale")
    what = {"TEST": "a legacy row keyed on the raw ast hash; not a validation"}
    return {"hash": X.exact_hash(d["def"]), "context": V.context_hash(what), "checker": "TEST-ONLY", "checker_version": "0",
            "result": "proved", "proof_hash": None, "proof_at": None, "note": "TEST ROW (legacy key)",
            "detail": {**V.detail([]), "keyed": "py-ast-1"}}, {V.context_hash(what): what}


def small_build():
    files = corpus()
    valids, contexts = V.from_lock(os.path.join(HOME, "index", "data", "samples.lock"), HOME)
    tv, tc = V.test_rows([r for f in files for r in f["fns"] if r["path"].startswith("json/")])
    sv, sc, skipped = V.from_survey(os.path.join(HOME, "survey", "sample-results-C.jsonl"), os.path.join(HOME, "survey", "sample.json"), STDLIB)
    n4 = one("N = 4\n" + SCALE, "scale")
    nv, nc = V.test_rows([n4])                               # a marked row for scale() with N = 4
    lv, lc = legacy_row()
    shutil.rmtree(WORK, ignore_errors=True)
    state = B.build(files, WORK, None, valids + tv + sv + nv + [lv], {**contexts, **tc, **sc, **nc, **lc}, bits=8, page=1024,
                    formats=("sqlite", "static", "state"), sources=sources())
    return state, len(valids), sv, skipped


def stores(state):
    return {"memory": Q.Memory(state),
            "static": S.Static(S.Dir(os.path.join(WORK, "static"))),
            "sqlite pages": S.SqlitePages(S.Dir(WORK)),
            "sqlite3": S.SqliteLocal(os.path.join(WORK, "index.sqlite"))}


def answer(store, d):
    a = Q.ask(store, d)
    return ([(r["id"], round(s, 9), diff, r["anchor"], r["blob"], r["source"], r["unit"]) for r, s, diff in a["similar"]],
            [(v["hash"], v["context"], v["checker"], v["result"], json.dumps(v["detail"], sort_keys=True)) for v in a["validations"]],
            a["read"])


def mutate(f, seed):
    """An edited copy of a def: one integer constant changed."""
    g = copy.deepcopy(f)
    nodes = [n for n in ast.walk(g) if isinstance(n, ast.Constant) and type(n.value) is int]
    if nodes:
        nodes[seed % len(nodes)].value += 1
    return g


def path_of(r):
    return os.path.join(HOME, "samples", r["path"]) if r["source"] == 0 else os.path.join(STDLIB, r["path"])


def test_formats(state):
    ss = stores(state)
    qs = []
    for slot, f in sorted(state.files.items()):
        with open(path_of({"source": f["source"], "path": f["path"]}), "rb") as fh:
            src = fh.read()
        ds, _ = C.describe(src)
        edited = X.parse(src)
        for k, (q, node) in enumerate(X.functions(edited)):                 # one constant changed in every def
            for n in [n for n in ast.walk(node) if isinstance(n, ast.Constant) and type(n.value) is int][k % 3:][:1]:
                n.value += 1
        es, _ = C.describe_tree(edited, src.splitlines(keepends=True))
        qs += ds[::3] + es[1::3]
    bad = {name: 0 for name in ss}
    for d in qs:
        ref = answer(ss["sqlite3"], d)
        for name, s in ss.items():
            bad[name] += answer(s, d) != ref
    ok(not any(bad.values()), f"shards, SQLite through our page reader, sqlite3 and memory give the same answers on "
       f"{len(qs)} queries (originals and edited copies)" + ("" if not any(bad.values()) else f": {bad}"))
    for page in (4096, 512):
        out = os.path.join(WORK, f"p{page}")
        os.makedirs(out, exist_ok=True)
        B.write_sqlite(os.path.join(out, "index.sqlite"), state, page)
        s = S.SqlitePages(S.Dir(out))
        n = sum(answer(s, d) != answer(ss["sqlite3"], d) for d in qs[:200])
        ok(n == 0, f"the page reader agrees with sqlite3 at page size {page}")
    return ss


# ---------------------------------------------------------------- validations

def test_validations(ss, nlock):
    src = open(os.path.join(HOME, "samples", "crc32.py"), "rb").read()
    orig = Q.one(src, "crc32")
    h = orig["hash"]
    for name, s in ss.items():
        a = Q.ask(s, orig)
        ok(a["validations"] and all(v["hash"] == h for v in a["validations"]) and a["validations"][0]["result"] == "proved"
           and a["validations"][0]["detail"]["grade"] == "declared",
           f"{name}: the original crc32 has its validation from the lock, under declared or stated assumptions")
    tree = X.parse(src)
    f = next(f for q, f in X.functions(tree) if q == "crc32")
    tree.body[tree.body.index(f)] = mutate(f, 0)
    near = next(d for d in C.describe_tree(tree, src.splitlines(keepends=True))[0] if d["qualname"] == "crc32")
    renamed = Q.one(src.replace(b"crc", b"acc").replace(b"def acc32", b"def crc32"), "crc32")
    for label, g in (("one constant changed", near), ("locals renamed", renamed)):
        for name, s in ss.items():
            a = Q.ask(s, g)
            top = a["similar"][0][0]["hash"] if a["similar"] else None
            ok(not a["validations"] and top == h, f"{name}, crc32 with {label}: the original is the top similar "
               f"function, and no validation is returned")

    def faulty(store, h, context=None):                   # planted: falls back to fingerprint similarity
        rows = store.validations(h)
        if rows:
            return rows
        ranked, _, _ = Q.search(store, near["feats"])
        return store.validations(store.function(ranked[0][0])["hash"]) if ranked else []
    for name, s in ss.items():
        live = bool(faulty(s, near["hash"]))
        ok(live and raises(lambda: Q.ask(s, near, lookup=faulty)), f"{name}: planted fault (a lookup that falls back to "
           f"fingerprint similarity) returns a validation and is caught")

    # planted: a lookup that falls back to the hash over Python's raw ast (the key of the first version)
    n4, n0 = one("N = 4\n" + SCALE, "scale"), one("N = 0\n" + SCALE, "scale")

    def ast_fallback(store, h, context=None):
        return store.validations(h) or store.validations(X.exact_hash(n0["def"]))
    for name, s in ss.items():
        good = [v["note"] for v in Q.ask(s, n4)["validations"]]
        none = Q.ask(s, n0)["validations"]
        live = [v["result"] for v in ast_fallback(s, n0["hash"])]
        ok(good == ["TEST ROW: not a validation"] and not none and live == ["proved"] and raises(lambda: Q.ask(s, n0, lookup=ast_fallback)),
           f"{name}: scale() with N = 4 has its row, with N = 0 it has none; planted fault (a lookup that falls back to the "
           f"raw ast hash) returns 'proved' for N = 0 and is caught")
        ok(raises(lambda: V.lookup(s, X.exact_hash(n0["def"]))), f"{name}: a row keyed on the raw ast hash is refused even when asked for by that hash")

    class Loose(S.Static):                                 # planted: the shard's rows without the hash check
        def validations(self, h):
            return [{**r, "hash": bytes.fromhex(r["hash"]), "context": bytes.fromhex(r["context"])}
                    for r in json.loads(self._file(S.valid_name(h)))]
    s = Loose(S.Dir(os.path.join(WORK, "static")))
    victim = ss["sqlite3"].db.execute("SELECT hash FROM validation ORDER BY hash LIMIT 1").fetchone()[0]
    fake = victim[:1] + hashlib.sha256(b"other code").digest()[1:]          # same shard, other code
    live = bool(s.validations(fake))
    ok(live and raises(lambda: V.lookup(s, fake)), "planted fault (a shard read that drops the full-hash check) returns a row and is caught")


def test_survey(ss, state, sv, skipped):
    ok(len(sv) + len(skipped) == 300 and len(sv) >= 290, f"survey: {len(sv)} of the 300 sampled functions became validation "
       f"rows; {len(skipped)} skipped" + "".join(f" [{s}]" for s in skipped[:3]))
    sites = sum(len(v["detail"]["obligations"]) for v in sv)
    counts = {}
    for v in sv:
        for o in v["detail"]["obligations"]:
            k = o["result"] if o["result"] not in V.SETTLED else f"{o['result']}, {o['grade']}"
            counts[k] = counts.get(k, 0) + 1
    print(f"      survey rows: {sites} sites: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
    print(f"      by function: " + ", ".join(f"{sum(v['result'] == r for v in sv)} {r}" for r in ("proved", "not proved", "no obligations"))
          + "; of the functions with something proved or moved, by the worst grade of it: "
          + ", ".join(f"{sum(v['detail']['grade'] == g and any(o['result'] in V.SETTLED for o in v['detail']['obligations']) for v in sv)} {g}" for g in V.GRADES))
    guessed = next(v for v in sv if v["detail"]["grade"] == "guessed" and v["detail"]["counts"].get("proved"))
    clean = next(v for v in sv if v["detail"]["grade"] == "none" and v["detail"]["counts"].get("proved"))
    for name, s in ss.items():
        g, c = V.lookup(s, guessed["hash"]), V.lookup(s, clean["hash"])
        ok(len(g) == 1 and g[0]["detail"]["grade"] == "guessed" and "GUESSED" in V.says(g[0]) and
           any(o["result"] == "proved" and o["grade"] == "guessed" and o["classes"] for o in g[0]["detail"]["obligations"]),
           f"{name}: a lookup by hash of a function proved under a guessed assumption says GUESSED, per obligation and in the line shown")
        ok(len(c) == 1 and c[0]["detail"]["grade"] == "none" and "GUESSED" not in V.says(c[0]),
           f"{name}: a lookup of a function proved with no assumption says so, and does not say guessed")
    print("      " + V.says(guessed))

    def strip(rows):                                       # planted: a record that drops its assumption class
        return [{**v, "detail": {**v["detail"], "obligations": [{k: x for k, x in o.items() if k not in ("grade", "classes")}
                                                                for o in v["detail"]["obligations"]]}} for v in rows]

    class Dropped:
        def __init__(self, inner):
            self.inner = inner

        def validations(self, h):
            return strip(self.inner.validations(h))
    for name, s in ss.items():
        live = Dropped(s).validations(guessed["hash"])
        ok(live and "grade" not in live[0]["detail"]["obligations"][0] and raises(lambda: V.lookup(Dropped(s), guessed["hash"])),
           f"{name}: planted fault (a record that drops its assumption class) is caught at the lookup")
    whole = [{**v, "detail": {k: x for k, x in v["detail"].items() if k != "grade"}} for v in [guessed]]
    ok(raises(lambda: V.checked(guessed["hash"], whole)), "a row without its overall grade is refused")
    better = [{**guessed, "detail": {**guessed["detail"], "grade": "none"}}]
    ok(raises(lambda: V.checked(guessed["hash"], better)), "a row that claims a better grade than its results have is refused")
    text = b"".join(gzip.decompress(state.shard(n)) for n in state.names() if n.startswith(("fn/", "valid/")))
    quoted = [s["text"] for line in open(os.path.join(HOME, "survey", "sample-results-C.jsonl")) for s in json.loads(line)["sites"] if len(s["text"]) > 12]
    lines = [x.strip() for f in ("crc32.py", "ean13.py", "varint.py") if os.path.exists(os.path.join(HOME, "samples", f))
             for x in open(os.path.join(HOME, "samples", f), "rb").read().split(b"\n") if len(x.strip()) > 24 and not x.strip().startswith(b"#")]
    ok(not any(q.encode() in text for q in quoted) and not any(x in text for x in lines) and lines,
       f"no source text in the records: none of {len(quoted)} site texts of the survey and none of {len(lines)} source lines of the samples is in them")
    return guessed


# ---------------------------------------------------------------- pointers and the file layer

def test_files(ss, state):
    st = ss["static"]
    p = os.path.join(HOME, "samples", "crc32.py")
    src = open(p, "rb").read()
    d = Q.one(src, "crc32")
    rec = st.function(st.exact(d["hash"])[0])
    meta = st.meta()
    source = meta["sources"][rec["source"]]
    lines = src.splitlines(keepends=True)
    ok(rec["anchor"] == hashlib.sha256(b"".join(lines[rec["line"] - 1:rec["end_line"]])).digest() and st.anchor(rec["anchor"]) == st.exact(d["hash"]),
       "pointer: the record's anchor is the SHA-256 of the lines it points at, and the anchor finds the record")
    try:
        git = subprocess.run(["git", "-C", HOME, "hash-object", p], capture_output=True, text=True, check=True).stdout.strip()
        at_head = subprocess.run(["git", "-C", HOME, "rev-parse", f"{source['commit']}:{source['prefix']}{rec['path']}"],
                                 capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        git = at_head = None
    ok(git == rec["blob"].hex() == at_head and len(source["commit"] or "") == 40, "pointer: the record's blob hash is what `git hash-object` "
       "gives, and the repository holds that blob at the pointer's commit and path (checked in the local clone)")
    cp = meta["sources"][1]
    ok(cp["repo"] == B.CPYTHON and cp["ref"] == "v" + sys.version.split()[0] and cp["commit"] is None and "derived" in cp["derived"],
       f"pointer: the standard library points at the tag {cp['ref']} of {cp['repo']}, marked as derived, with no commit claimed")
    e, why = F.known(st, src)
    ok(why == "known" and e["hashes"] == [x[1] for x in F.hashes(src)] and e["places"][0][2] == "crc32.py",
       "file layer: one lookup by the file's blob hash gives the hashes of all its functions")
    before = st.f.requests
    S.Static(st.f).file(C.blob_hash(src))
    ok(st.f.requests - before == 1, "file layer: that lookup is one GET")
    ok(F.known(st, src + b"\n# a comment\n") == (None, "unknown"), "file layer: the file with one more comment line is not known (other bytes)")
    other = S.Static(S.Dir(os.path.join(WORK, "static")))
    other.meta = lambda: {**meta, "rules": "other rules"}
    ok(F.known(other, src) == (None, "rules"), "file layer: under another rules version the stored hashes are not used")
    old = b"N = 4\n\ndef f(x):\n    return x // N\n\ndef g(x):\n    return x + 1\n\ndef h(x):\n    return x - 1\n"
    new = b"N = 0\n\ndef f(x):\n    return x // N\n\ndef g(x):\n    # a comment\n    return x + 1\n\ndef h(x):\n    return x - 2\n"
    olds = [x[1] for x in F.hashes(old)]
    rows = F.compare(olds, new)
    ok([(q, same) for q, _, same in rows] == [("f", False), ("g", True), ("h", False)] and F.checked(olds, new, rows) == rows,
       "file layer: of two versions, g (only a comment added) is unchanged by hash; f (its constant changed in another line) and h are not")
    ok(F.hint(old, new) == {"g", "h"}, "file layer: the text diff touches g and h, and not f: as a hint it is wrong both ways here")

    def from_diff(old, new):                               # planted: unchanged because the diff did not touch it
        names = {q: h for q, h, _, _ in F.hashes(old)}
        touched = F.hint(old, new)
        return [(q, names.get(q, h), q not in touched and q in names) for q, h, _, _ in F.hashes(new)]
    bad = from_diff(old, new)
    ok(("f", True) in [(q, same) for q, _, same in bad] and raises(lambda: F.checked(olds, new, bad)),
       "planted fault (a file-layer answer taken from a text diff) calls f unchanged and is caught")


# ---------------------------------------------------------------- the client-side check

def tampered(name, change):
    """A copy of the static layout with one thing changed by `change(folder)`."""
    out = os.path.join(WORK, "tampered-" + name)
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(os.path.join(WORK, "static"), out)
    change(out)
    return out


def rewrite(folder, name, f):
    p = os.path.join(folder, name)
    with open(p, "rb") as fh:
        data = gzip.decompress(fh.read())
    with open(p, "wb") as fh:
        fh.write(S.gz(f(data)))


def test_verify(ss, state):
    static = os.path.join(WORK, "static")
    p = os.path.join(HOME, "samples", "crc32.py")
    src = open(p, "rb").read()
    v = W.Verifier(static)
    got = v.verify(src, "crc32", {"repo": "https://github.com/punnerud/rattle-types", "path": "src/samples/crc32.py"})
    ok(len(got) == 1 and got[0][2] and got[0][2][0]["result"] == "proved" and len(v.gets) == 5,
       f"verify: crc32 of samples/crc32.py is accepted with its validation, in {len(v.gets)} GETs")
    ok("this client cannot recompute it" in W.report(*got[0]) and "not checked here" in W.report(*got[0]),
       "verify: the report says what was not checked")
    ok(raises(lambda: W.Verifier(static).verify(src, "crc32", {"repo": "https://example.org/other"}), W.Refused),
       "verify: another repository than the one expected is refused (pointer)")
    edited = src.replace(b"0xEDB88320", b"0xEDB88321")
    ok(edited != src and raises(lambda: W.Verifier(static).verify(edited, "crc32"), LookupError),
       "verify: the function with one constant changed is not in the index (another anchor); nothing is returned")
    moved = b"# one more line\n" + src
    r = raises(lambda: W.Verifier(static).verify(moved, "crc32"), W.Refused)
    ok(r and "pointer" in r, "verify: the same function text in a file with other bytes is refused (pointer: another blob hash)")
    # two functions of one file: check_digit is proved, valid is not. Point check_digit's record at valid's lines
    src = open(os.path.join(HOME, "samples", "ean13.py"), "rb").read()
    ds, _ = C.describe(src)
    crc = next(d for d in ds if d["qualname"] == "check_digit")
    other = next(d for d in ds if d["qualname"] == "valid")
    ok(W.Verifier(static).verify(src, "valid")[0][2][0]["result"] == "not proved", "verify: valid of samples/ean13.py is accepted, as not proved")
    fid = ss["static"].exact(crc["hash"])[0]

    def swap(folder):                                      # an index that answers valid's anchor with check_digit's record
        def block(data):
            rows = json.loads(data)
            for r in rows:
                if r["id"] == fid:
                    r["line"], r["end_line"] = other["line"], other["end_line"]
            return json.dumps(rows, separators=(",", ":")).encode()
        rewrite(folder, "fn/%d.json.gz" % (fid // S.BLOCK), block)
        rewrite(folder, S.exact_name(other["anchor"]), lambda data: S.pack_exact(2, other["anchor"], [fid]))
    bad_index = tampered("anchor", swap)
    r = raises(lambda: W.Verifier(bad_index).verify(src, other["qualname"]), W.Refused)

    class NoAnchor(W.Verifier):                            # planted: a verifier that skips the anchor check
        def check_anchor(self, record, anchor):
            pass
    live = NoAnchor(bad_index).verify(src, other["qualname"])
    ok(r and "anchor" in r and live and live[0][2] and live[0][2][0]["result"] == "proved",
       f"planted fault (a verifier that skips the anchor check) returns check_digit's 'proved' for {other['qualname']} from a wrong "
       f"index; the real verifier refuses it (anchor)")
    # a wrong index that gives another function's validation row: the hash check
    crc_rows = json.loads(gzip.decompress(open(os.path.join(static, S.valid_name(crc["hash"])), "rb").read()))
    row = next(x for x in crc_rows if x["hash"] == crc["hash"].hex())

    def graft(folder):
        rewrite(folder, S.valid_name(other["hash"]), lambda data: json.dumps(json.loads(data) + [row]).encode())

    class AnyRow(W.Verifier):
        def rows(self, data, h):
            return json.loads(data)
    grafted = tampered("hash", graft)
    r = raises(lambda: AnyRow(grafted).verify(src, other["qualname"]), W.Refused) if S.valid_name(other["hash"]) != S.valid_name(crc["hash"]) else "hash (same shard)"
    ok(r and "hash" in r, "verify: a validation row of another hash, returned by a reader that does not filter, is refused (hash)")

    def nograde(folder):
        def f(data):
            rows = json.loads(data)
            for x in rows:
                for o in x["detail"]["obligations"]:
                    o.pop("grade", None), o.pop("classes", None)
            return json.dumps(rows).encode()
        rewrite(folder, S.valid_name(crc["hash"]), f)
    r = raises(lambda: W.Verifier(tampered("grade", nograde)).verify(src, "check_digit"), W.Refused)
    ok(r and "assumptions" in r, "verify: a record that drops its assumption class is refused by the client too")

    def nofile(folder):
        rewrite(folder, S.file_name(C.blob_hash(src)), lambda data: b"")
    r = raises(lambda: W.Verifier(tampered("file", nofile)).verify(src, "check_digit"), W.Refused)
    ok(r and "file table" in r, "verify: an index whose file table does not know the file is refused (hash)")
    # over http, from serve.py, as a separate process and with -I
    port = 8750 + os.getpid() % 200
    srv = subprocess.Popen([sys.executable, "-I", os.path.join(HOME, "index", "run.py"), "serve", static, str(port)],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        srv.stdout.readline()
        run = lambda *a: subprocess.run([sys.executable, "-I", os.path.join(HOME, "index", "verify.py"), *a], capture_output=True, text=True)
        a = run(f"http://127.0.0.1:{port}", p, "crc32")
        b = run(static, p, "crc32")
        c = run(f"http://127.0.0.1:{port}", os.path.join(STDLIB, "heapq.py"), "heappush")
        ok(a.returncode == 0 and a.stdout == b.stdout and "accepted: crc32" in a.stdout and "5 GETs" in a.stdout,
           "verify.py as its own process (python3 -I): the same accepted answer from a folder and over http from serve.py")
        ok(c.returncode == 3 and "not in the index" in c.stdout, "verify.py: a function that the index does not hold gives exit status 3")
    finally:
        srv.terminate()
        srv.wait()
    with open(os.path.join(HOME, "index", "verify.py"), encoding="utf-8") as f:
        text = f.read()
    imports = sorted({n.names[0].name.split(".")[0] if isinstance(n, ast.Import) else (n.module or ".") for n in ast.walk(ast.parse(text))
                      if isinstance(n, (ast.Import, ast.ImportFrom))})
    ok(set(imports) <= set(sys.stdlib_module_names), f"verify.py imports the standard library only ({', '.join(imports)}); {len(text.splitlines())} lines")


# ---------------------------------------------------------------- incremental builds

def tree_bytes(d):
    out = {}
    for dp, _, fs in os.walk(d):
        for f in fs:
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, d)] = fh.read()
    return out


def full(files, name, state, slots=None):
    out = os.path.join(WORK, name)
    shutil.rmtree(out, ignore_errors=True)
    B.build(files, out, None, state.valids, state.contexts, bits=8, formats=("static",), sources=state.sources, slots=slots)
    return tree_bytes(os.path.join(out, "static"))


def test_incremental():
    inc = os.path.join(WORK, "inc")
    shutil.rmtree(inc, ignore_errors=True)
    v, c = V.from_lock(os.path.join(HOME, "index", "data", "samples.lock"), HOME)
    state = B.build(corpus(), inc, None, v, c, bits=8, formats=("static", "state"), sources=sources())
    total = len(state.names())
    path = "json/decoder.py"
    src = open(os.path.join(STDLIB, path), "rb").read()
    # replace: one function edited, one removed, one added, a module constant changed
    tree = X.parse(src)
    defs = [n for n in tree.body if isinstance(n, X.DEFS)]
    tree.body.remove(defs[-1])
    new = (ast.unparse(tree) + "\n\ndef added_here(a, b):\n    return (a * 31 + b) % 65521\n").replace("0x10000", "0x10001").encode()
    entry = B.file_entry(new, path, "3.15", 1)
    old_hashes = {r["hash"] for r in state.files[state.slots[path]]["fns"]}
    t = time.time()
    state = B.State.load(os.path.join(inc, "state.pickle"))
    state, n, gone = B.update(inc, path, entry, state)
    took = time.time() - t
    state.save(os.path.join(inc, "state.pickle"))
    v2 = [f if f["path"] != path else B.file_entry(new, path, "3.15", 1) for f in corpus()]
    want = full(v2, "inc-full", state)
    have = tree_bytes(os.path.join(inc, "static"))
    ok(have == want and n < total, f"incremental: one file replaced ({len(entry['fns'])} functions, {len(old_hashes - {r['hash'] for r in entry['fns']})} "
       f"old hashes gone) by writing {n} of {total} files ({gone} deleted, {took:.1f} s); every file is byte-identical to a fresh full build")
    st = S.Static(S.Dir(os.path.join(inc, "static")))
    stale = [h for h in old_hashes - {r["hash"] for r in entry["fns"]} if st.exact(h)]
    ok(not stale and st.file(C.blob_hash(src)) is None and st.file(C.blob_hash(new)) is not None and not B.audit(inc, state),
       "incremental: no old hash, and not the old blob, is still found; the audit of the folder against the state is clean")
    # the same content again: nothing but the always-written hot file may differ, and it does not
    state, n, gone = B.update(inc, path, B.file_entry(new, path, "3.15", 1), state)
    ok(tree_bytes(os.path.join(inc, "static")) == want, f"incremental: replacing a file by itself changes no byte ({n} files written)")
    # add a file
    extra = b"LIMIT = 9\n\ndef clamp(x):\n    return x % LIMIT\n\ndef twice(xs):\n    return [x * 2 for x in xs]\n"
    e = B.file_entry(extra, "added/new_module.py", "3.15", 0)
    state, n, gone = B.update(inc, e["path"], e, state)
    v3 = v2 + [B.file_entry(extra, "added/new_module.py", "3.15", 0)]
    have = tree_bytes(os.path.join(inc, "static"))
    ok(have == full(v3, "inc-full", state, dict(state.slots)) and n < total and not B.audit(inc, state),
       f"incremental: a new file added by writing {n} of {len(state.names())} files; byte-identical to a full build with the same file numbers")
    fresh = full(v3, "inc-fresh", state)
    print(f"      (a fresh full build numbers the files by path, so it differs from the updated one in {sum(have.get(k) != x for k, x in fresh.items())} "
          f"of {len(fresh)} files: the new file took the next free number, not its place in path order)")
    # remove it again
    state, n, gone = B.update(inc, e["path"], None, state)
    ok(tree_bytes(os.path.join(inc, "static")) == want and not B.audit(inc, state),
       f"incremental: the file removed again ({n} files written, {gone} deleted): byte-identical to the build before it was added")

    def lazy(state, path, entry):                          # planted: leaves what the old functions had in place
        old = state.files[state.slots[path]]
        keep = {S.exact_name(r[f]) for r in old["fns"] for _, f in S.EXACT_KINDS} | {S.file_name(old["blob"])}
        dirty, gone = B.State.replace(state, path, entry)
        return dirty - keep, set()
    path = "json/encoder.py"
    src = open(os.path.join(STDLIB, path), "rb").read()
    tree = X.parse(src)
    for n_ in [n_ for n_ in tree.body if isinstance(n_, X.DEFS)][-1:]:
        tree.body.remove(n_)
    olds = {r["hash"] for r in state.files[state.slots[path]]["fns"]}
    entry = B.file_entry(ast.unparse(tree).encode(), path, "3.15", 1)
    state, n, gone = B.update(inc, path, entry, state, replace=lazy)
    st = S.Static(S.Dir(os.path.join(inc, "static")))
    stale = [h for h in olds - {r["hash"] for r in entry["fns"]} if st.exact(h)]
    bad = B.audit(inc, state)
    ok(stale and st.file(C.blob_hash(src)) is not None and bad,
       f"planted fault (an incremental build that leaves a stale record): {len(stale)} removed functions and the old file are still "
       f"found by hash; the audit catches it ({len(bad)} files are not what a full build writes)")
    again = full([f for _, f in sorted(state.files.items())], "inc-full", state, dict(state.slots))
    ok(tree_bytes(os.path.join(inc, "static")) != again, "      and the byte comparison with a full build catches it too")


def main(argv=()):
    os.makedirs(WORK, exist_ok=True)
    test_hashes()
    test_core()
    test_seeds()
    state, nlock, sv, skipped = small_build()
    print(f"      small build: {len(state.files)} files, {len(state.recs)} functions, {len(state.post)} stored features, "
          f"{len(state.valids)} validations ({nlock} from the lock, {len(sv)} from the survey)")
    ss = test_formats(state)
    test_validations(ss, nlock)
    test_survey(ss, state, sv, skipped)
    test_files(ss, state)
    test_verify(ss, state)
    test_incremental()
    print(f"{len(FAILS)} failed" if FAILS else "all passed")
    return 1 if FAILS else 0
