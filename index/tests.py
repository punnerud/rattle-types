"""Tests of the lookup index, with planted faults that must be caught.

    taskpolicy -b python3 -I index/run.py test

Builds a small index (the samples and two packages of the standard library) in scratch/index/test/.
"""
import ast
import copy
import hashlib
import json
import os
import subprocess
import sys
import sysconfig

from . import build as B
from . import features as X
from . import query as Q
from . import store as S
from . import validate as V

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(HOME, "scratch", "index", "test")
STDLIB = sysconfig.get_paths()["stdlib"]
FAILS = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what)
    if not cond:
        FAILS.append(what)


def fn(src, name=None):
    fns = X.functions(X.parse(src))
    return next(f for q, f in fns if name is None or q == name)


# ---------------------------------------------------------------- hashes

CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from index import build as B, features as X
recs = []
for root in sys.argv[2:]:
    recs += B.records(X.parse(open(root, "rb").read()), root, "3.15")
df = B.fingerprints(recs)
print(json.dumps({"seed_probe": hash("seed probe"),
                  "rows": [[r["qualname"], r["hash"].hex(), r["shape"].hex(), [h.hex() for h in r["fp"]],
                            sorted((h.hex(), g) for h, g in r["feats"].items())] for r in recs]}))
"""


def test_seeds():
    files = sorted(os.path.join(HOME, "samples", f) for f in os.listdir(os.path.join(HOME, "samples")) if f.endswith(".py"))
    files += [os.path.join(STDLIB, "textwrap.py"), os.path.join(STDLIB, "json", "decoder.py")]
    outs = []
    for seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        # -I would imply -E, which ignores PYTHONHASHSEED; -P -s keep the path safe and let the seed through
        r = subprocess.run([sys.executable, "-P", "-s", "-c", CHILD, HOME, *files], env=env, capture_output=True, check=True)
        outs.append(json.loads(r.stdout))
    ok(len({o["seed_probe"] for o in outs}) == 3, "the three child processes really had different hash seeds")
    ok(all(o["rows"] == outs[0]["rows"] for o in outs), f"hashes, shapes, features and fingerprints equal under 3 hash seeds "
       f"({len(outs[0]['rows'])} functions)")


def test_hashes():
    a = fn("def f(a, b):\n    x = a + b\n    return x * 2\n")
    b = fn("def f(p, q):\n    y = p + q\n    return y * 2\n")
    c = fn("def g(p, q):\n    y = p + q\n    return y * 2\n")
    ok(X.shape_hash(a) == X.shape_hash(b) and X.exact_hash(a) != X.exact_hash(b),
       "a pure rename of locals: same shape hash, different exact hash")
    ok(X.shape_hash(b) == X.shape_hash(c) and X.exact_hash(b) != X.exact_hash(c),
       "a renamed function: same shape hash, different exact hash")
    d = fn("def f(a, b):\n    return a - b\n")
    e = fn("def f(a, b):\n    return b - a\n")
    ok(X.shape_hash(d) != X.shape_hash(e) and X.exact_hash(d) != X.exact_hash(e), "a-b and b-a differ in shape hash")
    ok(X.features(d) != X.features(e), "a-b and b-a differ in their numbered features")
    f = fn('def f(a, b):\n    "doc"\n    # note\n    return (a -\n            b)\n')
    ok(X.exact_hash(f) == X.exact_hash(d), "docstring, comments and layout do not change the exact hash")
    g = fn("def f(a, b):\n    return a - 1\n")
    h = fn("def f(a, b):\n    return a - 2\n")
    ok(X.exact_hash(g) != X.exact_hash(h) and X.shape_hash(g) != X.shape_hash(h), "a changed constant changes both hashes")
    i = fn("def f(a, b):\n    return a - b\n")
    i.type_params = []                                       # a field that older Pythons do not have
    ok(X.exact_hash(i) == X.exact_hash(d), "an empty field is left out of the text (new Python versions add such fields)")


# ---------------------------------------------------------------- a small build

def small_build():
    recs = B.scan(os.path.join(HOME, "samples"), "3.15")
    for p in ("json", "email"):
        recs += [{**r, "path": p + "/" + r["path"]} for r in B.scan(os.path.join(STDLIB, p), "3.15")]
    valids, contexts = V.from_lock(os.path.join(HOME, "index", "data", "samples.lock"), HOME)
    tv, tc = V.test_rows([r for r in recs if r["path"].startswith("json/")])
    recs, df, post = B.build(recs, WORK, None, valids + tv, {**contexts, **tc}, bits=8, page=1024)
    return recs, post, valids + tv


def stores(recs, post, valids):
    head, sketch = S.unpack_hot(__import__("gzip").decompress(open(os.path.join(WORK, "static", "hot.bin.gz"), "rb").read()))
    return {"memory": Q.Memory(recs, post, head, sketch, valids),
            "static": S.Static(S.Dir(os.path.join(WORK, "static"))),
            "sqlite pages": S.SqlitePages(S.Dir(WORK)),
            "sqlite3": S.SqliteLocal(os.path.join(WORK, "index.sqlite"))}


def answer(store, f):
    a = Q.ask(store, f)
    return ([(r["id"], round(s, 9), d) for r, s, d in a["similar"]],
            [(v["hash"], v["context"], v["checker"], v["result"]) for v in a["validations"]], a["read"])


def mutate(f, seed):
    """An edited copy: one integer constant changed, or one comparison flipped."""
    g = copy.deepcopy(f)
    nodes = [n for n in ast.walk(g) if isinstance(n, ast.Constant) and type(n.value) is int]
    if nodes:
        nodes[seed % len(nodes)].value += 1
    return g


def test_formats(recs, post, valids):
    ss = stores(recs, post, valids)
    trees = {}
    for r in recs:
        base = os.path.join(HOME, "samples") if "/" not in r["path"] else STDLIB
        p = os.path.join(base, r["path"])
        trees.setdefault(p, dict(X.functions(X.parse(open(p, "rb").read()))))
    qs = []
    for k, r in enumerate(recs[::3]):
        base = os.path.join(HOME, "samples") if "/" not in r["path"] else STDLIB
        f = trees[os.path.join(base, r["path"])][r["qualname"]]
        qs += [f, mutate(f, k)]
    bad = {name: 0 for name in ss}
    for f in qs:
        ref = answer(ss["sqlite3"], f)
        for name, s in ss.items():
            bad[name] += answer(s, f) != ref
    ok(not any(bad.values()), f"shards, SQLite through our page reader, sqlite3 and memory give the same answers on "
       f"{len(qs)} queries (originals and edited copies)" + ("" if not any(bad.values()) else f": {bad}"))
    for page in (4096, 512):
        out = os.path.join(WORK, f"p{page}")
        B.build(recs, out, None, valids, {}, page=page, formats=("sqlite",))
        s = S.SqlitePages(S.Dir(out))
        n = sum(answer(s, f) != answer(ss["sqlite3"], f) for f in qs[:200])
        ok(n == 0, f"the page reader agrees with sqlite3 at page size {page}")
    return ss


def test_validations(ss):
    src = open(os.path.join(HOME, "samples", "crc32.py"), "rb").read()
    orig = fn(src, "crc32")
    h = X.exact_hash(orig)
    for name, s in ss.items():
        a = Q.ask(s, orig)
        ok(a["validations"] and all(v["hash"] == h for v in a["validations"]) and a["validations"][0]["result"] == "proved",
           f"{name}: the original crc32 has its validation from the lock")
    near = mutate(orig, 0)
    renamed = fn(src.replace(b"crc", b"acc").replace(b"def acc32", b"def crc32"), "crc32")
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
        _, _, feats, _ = Q.describe(near)
        ranked, _, _ = Q.search(store, feats)
        return store.validations(store.function(ranked[0][0])["hash"]) if ranked else []
    for name, s in ss.items():
        live = bool(faulty(s, X.exact_hash(near)))
        try:
            Q.ask(s, near, lookup=faulty)
            caught = False
        except AssertionError:
            caught = True
        ok(live and caught, f"{name}: planted fault (a lookup that falls back to fingerprint similarity) returns a "
           f"validation and is caught")

    class Loose(S.Static):                                 # planted: the shard's rows without the hash check
        def validations(self, h):
            name = "valid/" + S.shard_name(S.prefix(h, S.VALID_BITS), S.VALID_BITS).replace(".bin", ".json")
            return [{**r, "hash": bytes.fromhex(r["hash"]), "context": bytes.fromhex(r["context"])}
                    for r in json.loads(self._file(name))]
    s = Loose(S.Dir(os.path.join(WORK, "static")))
    victim = ss["sqlite3"].db.execute("SELECT hash FROM validation ORDER BY hash LIMIT 1").fetchone()[0]
    fake = victim[:1] + hashlib.sha256(b"other code").digest()[1:]          # same shard, other code
    live = bool(s.validations(fake))
    try:
        V.lookup(s, fake)
        caught = False
    except AssertionError:
        caught = True
    ok(live and caught, "planted fault (a shard read that drops the full-hash check) returns a row and is caught")

def main(argv=()):
    test_hashes()
    test_seeds()
    recs, post, valids = small_build()
    print(f"      small build: {len(recs)} functions, {len(post)} stored features, {len(valids)} validations")
    ss = test_formats(recs, post, valids)
    test_validations(ss)
    print(f"{len(FAILS)} failed" if FAILS else "all passed")
    return 1 if FAILS else 0
