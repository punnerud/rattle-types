"""Measurements on the standard library: query quality (3.10 functions queried in a 3.15 index) and the cost of the
two file formats. Parses only. Working files go to scratch/index/ (ignored by git).

    taskpolicy -b python3 -I index/run.py measure [quality] [formats] [http URL]
"""
import collections
import gzip
import os
import pickle
import random
import statistics
import sys
import sysconfig
import time

from . import build as B
from . import query as Q
from . import store as S
from . import validate as V

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(HOME, "scratch", "index")
NEW = sysconfig.get_paths()["stdlib"]
OLD = "/opt/homebrew/opt/python@3.10/Frameworks/Python.framework/Versions/3.10/lib/python3.10"
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:5.0f} s]", *a, flush=True)


def corpus(root, version):
    p = os.path.join(WORK, f"scan-{version}.pickle")
    if os.path.exists(p):
        with open(p, "rb") as f:
            return pickle.load(f)
    recs = B.scan(root, version)
    with open(p, "wb") as f:
        pickle.dump(recs, f, protocol=5)
    return recs


def keyed(recs):
    """(path, qualname) -> index, for names that occur once and have no ' (repeats are ambiguous across versions)."""
    c = collections.Counter((r["path"], r["qualname"]) for r in recs)
    return {(r["path"], r["qualname"]): i for i, r in enumerate(recs) if c[r["path"], r["qualname"]] == 1 and "'" not in r["qualname"]}


def setup():
    os.makedirs(WORK, exist_ok=True)
    new = corpus(NEW, "3.15")
    log(f"3.15: {len(new)} functions")
    old = corpus(OLD, "3.10")
    log(f"3.10: {len(old)} functions")
    valids, contexts = V.from_lock(os.path.join(HOME, "index", "data", "samples.lock"), HOME)
    out = os.path.join(WORK, "out")
    recs, df, post = B.build(new, out, None, valids, contexts, bits=12, page=1024, formats=("records",))
    head, sketch = None, None
    nk, ok = keyed(recs), keyed(old)
    changed = []
    for k, j in ok.items():
        i = nk.get(k)
        if i is None or old[j]["nodes"] < 10 or old[j]["hash"] == recs[i]["hash"]:
            continue
        changed.append((k, i, old[j]))
    changed.sort(key=lambda x: x[0])
    log(f"{len(df)} distinct features, {len(post)} stored; pairs changed between 3.10 and 3.15 (10+ nodes): {len(changed)}")
    return recs, df, post, valids, contexts, changed


def truth(recs):
    g = collections.defaultdict(set)
    for i, r in enumerate(recs):
        g[r["hash"]].add(i)
    return lambda i: g[recs[i]["hash"]]


def kept(old, new):
    return len(set(old["feats"]) & set(new["feats"])) / max(1, len(new["feats"]))


def quality(recs, post, changed):
    bits = S.sketch_bits_for(len(post))
    head = {"sketch_bits": bits, "functions": len(recs)}
    mem = Q.Memory(recs, post, head, S.make_sketch(post, bits))
    same = truth(recs)
    bands = {"all changed": changed,
             "small change (>=75 % kept)": [c for c in changed if kept(c[2], recs[c[1]]) >= 0.75],
             "medium (40-75 %)": [c for c in changed if 0.40 <= kept(c[2], recs[c[1]]) < 0.75],
             "large (<40 %)": [c for c in changed if kept(c[2], recs[c[1]]) < 0.40]}
    configs = [("fixed 3", 3, 3, 0), ("fixed 4", 4, 4, 0), ("fixed 5", 5, 5, 0), ("fixed 10", 10, 10, 0),
               ("adaptive 3->10, weak<0.5", 3, 10, 0.5), ("adaptive 4->10, weak<0.5", 4, 10, 0.5),
               ("adaptive 4->10, weak<0.7", 4, 10, 0.7), ("adaptive 5->10, weak<0.5", 5, 10, 0.5)]
    print(f"\nsketch: {bits} bits, {(1 << bits) // 2} bytes for {len(post)} stored features")
    print(f"{'set':28}{'n':>6}  {'config':26}{'1st':>7}{'top 3':>7}{'top 5':>7}{'missed':>7}{'read':>6}{'probes':>7}{'to 10':>7}")
    for name, ps in bands.items():
        for label, q0, q1, weak in configs:
            r1 = r3 = r5 = miss = nread = probes = hits = ext = 0
            for _, i, o in ps:
                ranked, nr, pr = Q.search(mem, o["feats"], q0, q1, weak)
                want = same(i)
                rank = next((k for k, (j, _) in enumerate(ranked, 1) if j in want), None)
                r1 += rank == 1
                r3 += rank is not None and rank <= 3
                r5 += rank is not None and rank <= 5
                miss += rank is None
                nread += nr
                probes += pr
                ext += nr > q0
            n = max(1, len(ps))
            print(f"{name:28}{len(ps):6}  {label:26}{r1 / n:7.1%}{r3 / n:7.1%}{r5 / n:7.1%}{miss / n:7.1%}"
                  f"{nread / n:6.1f}{probes / n:7.1f}{ext / n:7.1%}")
        print()


def tree_size(d):
    raw = gz = files = 0
    for dp, _, fs in os.walk(d):
        for f in fs:
            p = os.path.join(dp, f)
            files += 1
            gz += os.path.getsize(p)
            with open(p, "rb") as fh:
                b = fh.read()
            raw += len(gzip.decompress(b)) if f.endswith(".gz") else len(b)
    return raw, gz, files


def run_queries(make, sample, mode):
    """Mean and 95th percentile of requests and bytes per query, and bytes by kind of file.
    cold: a fresh reader per query, nothing cached. hot: a fresh reader per query that has the hot file (or the
    SQLite header, schema and sketch). warm: one reader for all queries; what was fetched once stays cached."""
    req, byt, answers, by = [], [], [], {}
    base = make()
    base.header()
    for _, i, o in sample:
        r = make() if mode == "cold" else base.fork() if mode == "hot" else base
        f = r.f
        before = (0, 0, {}) if mode == "cold" else (f.requests, f.bytes, dict(f.by))   # cold: a new fetcher, its opening reads count
        answers.append(ask_feats(r, o))
        req.append(f.requests - before[0])
        byt.append(f.bytes - before[1])
        for k, v in f.by.items():
            by[k] = by.get(k, 0) + v - before[2].get(k, 0)
    p95 = lambda xs: sorted(xs)[int(0.95 * len(xs))]
    return statistics.mean(req), p95(req), statistics.mean(byt), p95(byt), answers, {k: v / len(sample) for k, v in by.items()}


def ask_feats(store, o):
    """What `query.ask` does, from a record instead of a def: search, exact and shape lookups, top 3 records,
    validations."""
    ranked, nr, pr = Q.search(store, o["feats"])
    same = store.exact(o["hash"])
    ren = store.shape(o["shape"])
    picks = list(dict.fromkeys(same[:1] + ren[:1] + [i for i, _ in ranked]))[:3]
    recs = [store.function(i)["qualname"] for i in picks]
    v = V.lookup(store, o["hash"])
    return [(i, round(s, 9)) for i, s in ranked[:5]], picks, recs, [(x["result"], x["context"]) for x in v]


def row(label, files, raw, gz, ms):
    cells = "".join(f"{m[0]:7.1f}{m[2] / 1e3:8.1f}{m[3] / 1e3:7.1f}" for m in ms)
    print(f"{label:28}{files:6}{raw / 1e6:7.2f}{gz / 1e6:7.2f} {cells}", flush=True)


def formats(recs, post, valids, contexts, changed, http=None):
    sample = random.Random("index-3.10-3.15").sample(changed, min(1000, len(changed)))
    sample.sort(key=lambda x: x[0])
    print(f"\nformats: {len(sample)} queries from the 3.10-against-3.15 set, each a full query (search, exact and shape "
          f"lookups, top 3 records, validations).\ncold: nothing cached; hot: only the hot file (SQLite: header, schema, "
          f"sketch) cached; warm: one session, all fetched files or pages kept.\nreq = requests per query (mean), KB = "
          f"bytes per query (mean, then 95th percentile)")
    print(f"{'format':28}{'files':>6}{'MB':>7}{'gz MB':>7} {'cold':>7}{'':>15}{'hot':>7}{'':>15}{'warm':>7}")
    print(f"{'':48}" + "    req     KB    p95" * 3)
    ref = None
    for bits in (8, 10, 12, 14):
        out = os.path.join(WORK, f"out-b{bits}")
        B.build(recs, out, None, valids, contexts, bits=bits, formats=("static",))
        d = os.path.join(out, "static")
        raw, gz, files = tree_size(d)
        ms = [run_queries(lambda: S.Static(S.Dir(d)), sample, m) for m in ("cold", "hot", "warm")]
        ref = ref or ms[0][4]
        assert all(m[4] == ref for m in ms), "the shard layouts disagree"
        row(f"static, 2^{bits} post shards", files, raw, gz, ms)
        print(f"{'':28}hot file {os.path.getsize(os.path.join(d, 'hot.bin.gz')) / 1e3:.0f} KB; hot-mode bytes by kind: "
              + ", ".join(f"{k} {v / 1e3:.2f} KB" for k, v in sorted(ms[1][5].items())))
    for page in (1024, 4096):
        out = os.path.join(WORK, f"out-p{page}")
        B.build(recs, out, None, valids, contexts, page=page, formats=("sqlite",))
        p = os.path.join(out, "index.sqlite")
        raw = os.path.getsize(p)
        with open(p, "rb") as f:
            gz = len(gzip.compress(f.read(), 9))
        for ra in (False, True):
            ms = [run_queries(lambda: S.SqlitePages(S.Dir(out), readahead=ra), sample, m) for m in ("cold", "hot", "warm")]
            assert all(m[4] == ref for m in ms), "SQLite disagrees with the shards"
            row(f"sqlite, page {page}{', read-ahead' if ra else ''}", 1, raw, gz, ms)
        local = [ask_feats(S.SqliteLocal(p), o) for _, _, o in sample[:200]]
        assert local == ref[:200], "sqlite3 disagrees with the page reader"
    print("all formats gave the same answers on every query")
    if http:
        measure_http(http, sample, ref)


def measure_http(bases, sample, ref=None):
    """bases: 'STATIC_URL,RANGE_URL'. The shards from python3 -m http.server, SQLite from index/serve.py."""
    st, rg = bases.split(",")
    print(f"\nover HTTP on 127.0.0.1 ({len(sample)} queries; body bytes as received, headers not counted)")
    for label, make in (("static 2^12, http.server", lambda: S.Static(S.Http(st + "/out-b12/static"))),
                        ("sqlite 1024, serve.py", lambda: S.SqlitePages(S.Http(rg + "/out-p1024"))),
                        ("sqlite 4096, serve.py", lambda: S.SqlitePages(S.Http(rg + "/out-p4096")))):
        for mode in ("cold", "hot", "warm"):
            t = time.time()
            m = run_queries(make, sample, mode)
            if ref:
                assert m[4] == ref, "HTTP answers differ"
            print(f"  {label:26}{mode:5} requests {m[0]:5.1f} (p95 {m[1]}), bytes {m[2] / 1e3:6.1f} KB "
                  f"(p95 {m[3] / 1e3:.1f}); {(time.time() - t) / len(sample) * 1e3:.1f} ms per query", flush=True)


def main(argv):
    what = set(argv) or {"quality", "formats"}
    recs, df, post, valids, contexts, changed = setup()
    if "quality" in what:
        quality(recs, post, changed)
    http = argv[argv.index("http") + 1] if "http" in argv else None
    if "formats" in what:
        formats(recs, post, valids, contexts, changed, http)
    elif http:
        sample = random.Random("index-3.10-3.15").sample(changed, min(1000, len(changed)))
        sample.sort(key=lambda x: x[0])
        measure_http(http, sample)
    log("done")


if __name__ == "__main__":
    main(sys.argv[1:])
