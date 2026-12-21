"""Measurements on the standard library. Parses only. Working files go to scratch/index2/ (ignored by git).

    taskpolicy -b python3 -I index/run.py measure [quality] [files] [sizes] [incremental] [formats] [http URL]

    tune         the default query with the other feature size that was tried (3+ tree nodes)
    quality      3.10 functions queried in a 3.15 index, with fingerprints over Python's ast (as before the key
                 change) and over the checking tree (as now), on the same functions
    files        the file layer on the standard library of 3.14 against 3.15
    sizes        a full build of 3.15 with the survey's validations: bytes per function, shard sizes, GETs per lookup
    incremental  one file replaced in that build: files written, time, and byte equality with a full build
    formats      the shard-count and SQLite page-size table (slow; not run by default)
"""
import collections
import gzip
import os
import pickle
import random
import shutil
import statistics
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
WORK = os.path.join(HOME, "scratch", "index2")
NEW = sysconfig.get_paths()["stdlib"]
LIB = "/opt/homebrew/opt/python@{0}/Frameworks/Python.framework/Versions/{0}/lib/python{0}"
OLD, MID = LIB.format("3.10"), LIB.format("3.14")
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:5.0f} s]", *a, flush=True)


def scan_both(root, version):
    """File entries as build.scan gives them, and for every function also the hash and the features over Python's
    ast (features.py), as the index had them before the key change."""
    out = []
    for d, ds, fs in os.walk(root):
        ds[:] = sorted(x for x in ds if x not in B.SKIP_DIRS)
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            p = os.path.join(d, f)
            with open(p, "rb") as fh:
                src = fh.read()
            path = os.path.relpath(p, root).replace(os.sep, "/")
            e = B.file_entry(src, path, version)
            if e is None:
                continue
            defs = dict(X.functions(X.parse(src)))
            for r in e["fns"]:
                fn = defs[r["qualname"]]
                locs = X.local_names(fn)
                r["ast_hash"], r["ast_feats"], r["ast_nodes"] = X.exact_hash(fn), X.features(fn, locs), X.nodes(fn)
            out.append(e)
    return out


def corpus(root, version):
    p = os.path.join(WORK, f"scan-{version}.pickle")
    if os.path.exists(p):
        with open(p, "rb") as f:
            rules, files = pickle.load(f)
        if rules == C.rules():
            return files
    files = scan_both(root, version)
    with open(p, "wb") as f:
        pickle.dump((C.rules(), files), f, protocol=5)
    return files


def keyed(files):
    """(path, qualname) -> record, for names that have no ' (repeats are ambiguous across versions)."""
    return {(r["path"], r["qualname"]): r for f in files for r in f["fns"] if "'" not in r["qualname"]}


def variant(files, kind):
    """The same files with the hash and features of one kind: 'core' as they are, 'ast' over Python's ast."""
    if kind == "core":
        return files
    return [{**f, "fns": [{**r, "hash": r["ast_hash"], "feats": r["ast_feats"]} for r in f["fns"]]} for f in files]


def valids_all():
    v, c = V.from_lock(os.path.join(HOME, "index", "data", "samples.lock"), HOME)
    sv, sc, skipped = V.from_survey(os.path.join(HOME, "survey", "sample-results-C.jsonl"), os.path.join(HOME, "survey", "sample.json"), NEW)
    return v + sv, {**c, **sc}, len(v), len(sv), skipped


# ---------------------------------------------------------------- query quality, before and after the key change

def pairs(new, old, field):
    """Functions in both versions under the same path and name, 10 or more ast nodes in the old one, whose hash
    `field` differs: (key, id of the new one, old record)."""
    nk, ok = {(r["path"], r["qualname"]): fid for fid, r in new.recs.items() if "'" not in r["qualname"]}, keyed(old)
    out = [(k, nk[k], o) for k, o in ok.items() if k in nk and o["ast_nodes"] >= 10 and o[field] != new.recs[nk[k]][field]]
    return sorted(out, key=lambda x: x[0])


def quality():
    new_files, old_files = corpus(NEW, "3.15"), corpus(OLD, "3.10")
    log(f"3.15: {sum(len(f['fns']) for f in new_files)} functions with a tree, {sum(len(f['failed']) for f in new_files)} without; "
        f"3.10: {sum(len(f['fns']) for f in old_files)} and {sum(len(f['failed']) for f in old_files)}")
    configs = [("fixed 4", 4, 4, 0), ("fixed 10", 10, 10, 0), ("adaptive 4->10, weak<0.5 (default)", 4, 10, 0.5)]
    sets = {}
    for kind in ("ast", "core"):
        state = B.State(variant(new_files, kind))
        mem = Q.Memory(state)
        if not sets:
            base = B.State(new_files)                    # the pair sets are defined on the real records
            sets = {"A: ast hash changed (the set measured before)": pairs(base, old_files, "ast_hash"),
                    "B: core-tree hash changed": pairs(base, old_files, "hash")}
            both = {k for k, _, _ in sets["A: ast hash changed (the set measured before)"]} & {k for k, _, _ in sets["B: core-tree hash changed"]}
            log("pairs: " + ", ".join(f"{name.split(':')[0]} {len(ps)}" for name, ps in sets.items()) + f", in both {len(both)}")
            del base
        same = collections.defaultdict(set)
        for fid, r in state.recs.items():
            same[r["hash"]].add(fid)
        feats = "ast_feats" if kind == "ast" else "feats"
        log(f"fingerprints over {'Python ast' if kind == 'ast' else 'the checking tree'}: {len(state.df)} distinct features, {len(state.post)} stored")
        print(f"{'fingerprints':13}{'pair set':48}{'n':>6}  {'query':36}{'1st':>7}{'top 3':>7}{'top 5':>7}{'missed':>7}{'read':>6}{'probes':>7}")
        for name, ps in sets.items():
            bands = {"": ps}
            if kind == "core":
                share = lambda c: len(set(c[2][feats]) & set(state.recs[c[1]]["feats"])) / max(1, len(state.recs[c[1]]["feats"]))
                bands.update({" small (>=75 % kept)": [c for c in ps if share(c) >= 0.75], " medium (40-75 %)": [c for c in ps if 0.4 <= share(c) < 0.75],
                              " large (<40 %)": [c for c in ps if share(c) < 0.4]})
            for band, bs in bands.items():
                for label, q0, q1, weak in (configs if not band else configs[-1:]):
                    r1 = r3 = r5 = miss = nread = probes = 0
                    for _, i, o in bs:
                        ranked, nr, pr = Q.search(mem, o[feats], q0, q1, weak)
                        want = same[state.recs[i]["hash"]]
                        rank = next((k for k, (j, _) in enumerate(ranked, 1) if j in want), None)
                        r1 += rank == 1
                        r3 += rank is not None and rank <= 3
                        r5 += rank is not None and rank <= 5
                        miss += rank is None
                        nread += nr
                        probes += pr
                    n = max(1, len(bs))
                    print(f"{kind:13}{(name.split(':')[0] + band) if band else name:48}{len(bs):6}  {label:36}{r1 / n:7.1%}{r3 / n:7.1%}{r5 / n:7.1%}"
                          f"{miss / n:7.1%}{nread / n:6.1f}{probes / n:7.1f}", flush=True)
        del state, mem
    return new_files, sets["B: core-tree hash changed"]


def tune():
    """The default query with features of 3 or more tree nodes instead of 2, the other size that was tried (a
    tree node is coarser than an ast node: `a.b` is 2 tree nodes and 4 ast nodes)."""
    new_files, old_files = corpus(NEW, "3.15"), corpus(OLD, "3.10")
    C.MIN_NODES = 3
    for files, root in ((new_files, NEW), (old_files, OLD)):
        for f in files:
            with open(os.path.join(root, f["path"]), "rb") as fh:
                ds = {d["qualname"]: d["feats"] for d in C.describe(fh.read())[0]}
            for r in f["fns"]:
                r["feats"] = ds[r["qualname"]]
    state = B.State(new_files)
    mem = Q.Memory(state)
    same = collections.defaultdict(set)
    for fid, r in state.recs.items():
        same[r["hash"]].add(fid)
    log(f"features of {C.MIN_NODES}+ tree nodes: {len(state.df)} distinct, {len(state.post)} stored")
    for field in ("ast_hash", "hash"):
        ps = pairs(state, old_files, field)
        r1 = r5 = miss = 0
        for _, i, o in ps:
            ranked, nr, pr = Q.search(mem, o["feats"])
            want = same[state.recs[i]["hash"]]
            rank = next((k for k, (j, _) in enumerate(ranked, 1) if j in want), None)
            r1 += rank == 1
            r5 += rank is not None and rank <= 5
            miss += rank is None
        print(f"core, {C.MIN_NODES}+ nodes, pairs by {field}: n {len(ps)}, first {r1 / len(ps):.1%}, top 5 {r5 / len(ps):.1%}, missed {miss / len(ps):.1%}", flush=True)


# ---------------------------------------------------------------- the file layer, 3.14 against 3.15

def sources_of(root):
    out = {}
    for d, ds, fs in os.walk(root):
        ds[:] = sorted(x for x in ds if x not in B.SKIP_DIRS)
        for f in sorted(fs):
            if f.endswith(".py"):
                p = os.path.join(d, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, root).replace(os.sep, "/")] = fh.read()
    return out


def files_layer():
    old, new = sources_of(MID), sources_of(NEW)
    a, b = B.cpython_pointer(MID), B.cpython_pointer(NEW)
    log(f"file layer: {a['ref']} ({len(old)} files) against {b['ref']} ({len(new)} files), tests left out")
    both = sorted(set(old) & set(new))
    same = [p for p in both if C.blob_hash(old[p]) == C.blob_hash(new[p])]
    print(f"files in both: {len(both)}; only in {a['ref']}: {len(set(old) - set(new))}; only in {b['ref']}: {len(set(new) - set(old))}")
    print(f"files identical (same git blob hash): {len(same)} of {len(both)} = {len(same) / len(both):.1%}")
    fn_same_files = fn_changed = unchanged = full_unchanged = ast_unchanged = 0
    untouched_changed = touched_same = touched = unparsed = 0
    whole = 0                                            # changed files in which every function is unchanged
    for p in both:
        try:
            o, n = C.describe(old[p], feats=False)[0], C.describe(new[p], feats=False)[0]
        except (SyntaxError, ValueError):
            unparsed += 1
            continue
        if p in same:
            fn_same_files += len(n)
            continue
        oh = {d["hash"] for d in o}
        rows = [(d["qualname"], d["hash"], d["hash"] in oh) for d in n]           # what files.compare gives
        fn_changed += len(rows)
        unchanged += sum(s for _, _, s in rows)
        whole += bool(rows) and all(s for _, _, s in rows)
        of = {d["hash"] for d in C.describe_tree(X.parse(old[p]), old[p].splitlines(keepends=True), trim=False, feats=False)[0]}
        full_unchanged += sum(d["hash"] in of for d in C.describe_tree(X.parse(new[p]), new[p].splitlines(keepends=True), trim=False, feats=False)[0])
        oa = {X.exact_hash(d["def"]) for d in o}
        ast_unchanged += sum(X.exact_hash(d["def"]) in oa for d in n)
        hint = F.hint(old[p], new[p], [(d["qualname"], d["hash"], d["line"], d["end_line"]) for d in n])
        changed = {q for q, _, s in rows if not s}
        touched += len(hint)
        untouched_changed += len(changed - hint)
        touched_same += len(hint - changed)
    total = fn_same_files + fn_changed
    print(f"functions of {b['ref']} in files of both: {total}; in identical files: {fn_same_files} = {fn_same_files / total:.1%}")
    print(f"in the {len(both) - len(same) - unparsed} changed files: {fn_changed} functions, {unchanged} with a core-tree hash that the old file has "
          f"= {unchanged / fn_changed:.1%} identical; {fn_changed - unchanged} to check again")
    print(f"  changed files in which every function is unchanged (only comments, docstrings, layout or other top-level code changed): {whole}")
    print(f"  the same share with the module's whole constant table in every tree (not trimmed): {full_unchanged} = {full_unchanged / fn_changed:.1%}")
    print(f"  the same share by the hash over Python's raw ast (sees the def only, not the module): {ast_unchanged} = {ast_unchanged / fn_changed:.1%}")
    print(f"all functions that need no recheck of their own tree: {fn_same_files + unchanged} of {total} = {(fn_same_files + unchanged) / total:.1%}")
    print(f"the text diff as a hint, in the changed files: it touches {touched} functions; {untouched_changed} functions changed by hash "
          f"WITHOUT being touched (a diff taken as evidence would have called them unchanged); {touched_same} touched but unchanged by hash")
    if unparsed:
        print(f"({unparsed} files did not parse with this Python and were left out)")


# ---------------------------------------------------------------- sizes and requests

def tree_size(d):
    by = collections.defaultdict(lambda: [0, 0, 0, 0])   # kind -> files, raw, gz, largest gz
    for dp, _, fs in os.walk(d):
        for f in fs:
            p = os.path.join(dp, f)
            kind = os.path.relpath(p, d).split(os.sep)[0]
            with open(p, "rb") as fh:
                b = fh.read()
            x = by[kind]
            x[0] += 1
            x[1] += len(gzip.decompress(b)) if f.endswith(".gz") else len(b)
            x[2] += len(b)
            x[3] = max(x[3], len(b))
    return by


def full_build(new_files):
    out = os.path.join(WORK, "out")
    valids, contexts, nlock, nsurvey, skipped = valids_all()
    log(f"validations: {nlock} from the lock, {nsurvey} from the survey ({len(skipped)} skipped)")
    for s in skipped:
        print("   skipped:", s)
    shutil.rmtree(out, ignore_errors=True)
    files = [{k: v for k, v in f.items()} for f in new_files]
    state = B.build(files, out, None, valids, contexts, bits=12, formats=("static", "sqlite", "records", "state"), sources=[B.cpython_pointer(NEW)])
    log(f"built {out}: {len(state.files)} files, {len(state.recs)} functions, {len(state.df)} distinct features, {len(state.post)} stored")
    return out, state


def sizes(new_files, changed):
    out, state = full_build(new_files)
    static = os.path.join(out, "static")
    n = len(state.recs)
    by = tree_size(static)
    tot = [sum(x[i] for x in by.values()) for i in range(3)]
    print(f"\nthe static layout: {tot[0]} files, {tot[1] / 1e6:.2f} MB, {tot[2] / 1e6:.2f} MB as stored (gzip); {n} functions")
    print(f"{'part':14}{'files':>7}{'MB':>8}{'gz MB':>8}{'mean gz':>9}{'largest':>9}{'gz bytes per function':>24}")
    for kind, (files, raw, gz, big) in sorted(by.items()):
        print(f"{kind:14}{files:7}{raw / 1e6:8.2f}{gz / 1e6:8.2f}{gz / files:9.0f}{big:9}{gz / n:24.1f}")
    print(f"{'all':14}{tot[0]:7}{tot[1] / 1e6:8.2f}{tot[2] / 1e6:8.2f}{'':18}{tot[2] / n:24.1f}")
    sq = os.path.getsize(os.path.join(out, "index.sqlite"))
    print(f"index.sqlite: {sq / 1e6:.2f} MB ({sq / n:.0f} bytes per function); state.pickle (the builder's, not served): "
          f"{os.path.getsize(os.path.join(out, 'state.pickle')) / 1e6:.1f} MB")
    core, ast_ = collections.defaultdict(set), set()
    for r in state.recs.values():
        core[r["hash"]].add(r["ast_hash"])
        ast_.add(r["ast_hash"])
    merged = sum(1 for v in core.values() if len(v) > 1)
    print(f"distinct core-tree hashes: {len(core)}; distinct raw ast hashes: {len(ast_)}; core-tree hashes shared by functions "
          f"with different raw ast hashes: {merged} (the tree leaves out what the checker does not read)")
    print(f"functions that are units of the checker: {sum(r['unit'] for r in state.recs.values())}; nested in another function: {sum(not r['unit'] for r in state.recs.values())}")
    # requests per lookup
    rnd = random.Random("index2-lookups")
    ids = rnd.sample(sorted(state.recs), 1000)
    p95 = lambda xs: sorted(xs)[int(0.95 * len(xs))]

    def cost(label, f, items):
        req, byt = [], []
        for x in items:
            s = S.Static(S.Dir(static))
            f(s, x)
            req.append(s.f.requests)
            byt.append(s.f.bytes)
        print(f"  {label:66}{statistics.mean(req):5.1f} GETs {statistics.mean(byt) / 1e3:7.2f} KB (95th percentile {p95(byt) / 1e3:.2f})")
    print("\nlookups that need no hot file, each from nothing cached (1,000 functions; stored bytes as a static server sends them):")
    cost("validations of a hash (the client has the core-tree hash)", lambda s, i: V.lookup(s, state.recs[i]["hash"]), ids)
    cost("  and where that code lives (exact shard, record block, meta)", lambda s, i: (V.lookup(s, state.recs[i]["hash"]),
         s.function(s.exact(state.recs[i]["hash"])[0]), s.meta()), ids)
    cost("is this file known? (blob hash -> all its function hashes)", lambda s, slot: s.file(state.files[slot]["blob"]),
         rnd.sample(sorted(state.files), min(500, len(state.files))))
    vr, vb = [], []
    for i in ids[:300]:
        r = state.recs[i]
        with open(os.path.join(NEW, r["path"]), "rb") as fh:
            src = fh.read()
        if "'" in r["qualname"].rstrip("'"):             # a repeat inside a repeat: verify.py's naming does not reach it
            continue
        v = W.Verifier(static)
        v.verify(src, r["qualname"])
        vr.append(len(v.gets))
        vb.append(sum(os.path.getsize(os.path.join(static, g)) for g in v.gets))
    print(f"  {'verify.py: anchor, pointer and hash of one function of one file':66}{statistics.mean(vr):5.1f} GETs {statistics.mean(vb) / 1e3:7.2f} KB "
          f"(95th percentile {p95(vb) / 1e3:.2f}); {len(vr)} functions, all accepted")
    with_v = [v["hash"] for v in state.valids]
    cost("validations of a hash that has a survey row", lambda s, h: V.lookup(s, h), with_v)
    sample = random.Random("index-3.10-3.15").sample(changed, min(1000, len(changed)))
    print(f"\nfull queries ({len(sample)} changed 3.10 functions: similar functions, exact and shape lookups, top 3 records, validations):")
    for mode in ("cold", "hot", "warm"):
        m = run_queries(lambda: S.Static(S.Dir(static)), sample, mode)
        print(f"  {mode:5} {m[0]:5.1f} GETs {m[2] / 1e3:7.1f} KB (95th percentile {m[3] / 1e3:.1f}); by part: "
              + ", ".join(f"{k} {v / 1e3:.2f}" for k, v in sorted(m[5].items())))
    print(f"  hot file: {os.path.getsize(os.path.join(static, 'hot.bin.gz')) / 1e3:.0f} KB; meta file: {os.path.getsize(os.path.join(static, 'meta.json.gz'))} bytes")
    return out, state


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
    """What `query.ask` does, from a record: search, exact and shape lookups, top 3 records, validations."""
    ranked, nr, pr = Q.search(store, o["feats"])
    same = store.exact(o["hash"])
    ren = store.shape(o["shape"])
    picks = list(dict.fromkeys(same[:1] + ren[:1] + [i for i, _ in ranked]))[:3]
    recs = [store.function(i)["qualname"] for i in picks]
    v = V.lookup(store, o["hash"])
    return [(i, round(s, 9)) for i, s in ranked[:5]], picks, recs, [(x["result"], x["context"]) for x in v]


# ---------------------------------------------------------------- one file replaced in the full build

def incremental(new_files):
    src_out = os.path.join(WORK, "out")
    if not os.path.exists(os.path.join(src_out, "state.pickle")):
        full_build(new_files)
    out = os.path.join(WORK, "out-inc")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    shutil.copytree(os.path.join(src_out, "static"), os.path.join(out, "static"))
    shutil.copy(os.path.join(src_out, "state.pickle"), out)
    t = time.time()
    state = B.State.load(os.path.join(out, "state.pickle"))
    total = len(state.names())
    log(f"incremental: the state loaded in {time.time() - t:.1f} s; the layout has {total} files")
    print(f"{'file':26}{'functions':>10}{'worked out':>12}{'bytes changed':>15}{'deleted':>9}{'seconds':>9}  byte-identical to a full build")
    for path in ("heapq.py", "json/decoder.py", "argparse.py"):
        with open(os.path.join(NEW, path), "rb") as fh:
            src = fh.read()
        new = src + b"\n\ndef _added_for_the_measurement(a, b):\n    return (a * 31 + b) % 65521\n"
        entry = B.file_entry(new, path, "3.15", 0)
        t = time.time()
        dirty, gone = state.replace(path, entry)
        n = B.write_static(os.path.join(out, "static"), state, dirty, gone)
        took = time.time() - t
        t = time.time()
        fresh = B.State([f if f["path"] != path else B.file_entry(new, path, "3.15", 0) for f in
                         ({**f, "fns": [{k: v for k, v in r.items() if k != "fp"} for r in f["fns"]]} for _, f in sorted(state.files.items()))],
                        None, state.valids, state.contexts, 12, sources=state.sources)
        bad = B.audit(out, fresh)
        print(f"{path:26}{len(entry['fns']):10}{len(dirty):12}{n:15}{len(gone):9}{took:9.1f}  "
              f"{'yes' if not bad else 'NO: ' + str(bad[:5])} (all {total} files compared; the full build's state took {time.time() - t:.0f} s)", flush=True)


# ---------------------------------------------------------------- shard counts and SQLite page sizes (slow)

def row(label, files, raw, gz, ms):
    cells = "".join(f"{m[0]:7.1f}{m[2] / 1e3:8.1f}{m[3] / 1e3:7.1f}" for m in ms)
    print(f"{label:28}{files:6}{raw / 1e6:7.2f}{gz / 1e6:7.2f} {cells}", flush=True)


def formats(new_files, changed, http=None):
    valids, contexts, _, _, _ = valids_all()
    sample = random.Random("index-3.10-3.15").sample(changed, min(1000, len(changed)))
    print(f"\nformats: {len(sample)} full queries. cold: nothing cached; hot: only the hot file (SQLite: header, schema, "
          f"sketch) cached; warm: one session.\nreq = requests per query (mean), KB = bytes per query (mean, then 95th percentile)")
    print(f"{'format':28}{'files':>6}{'MB':>7}{'gz MB':>7} {'cold':>7}{'':>15}{'hot':>7}{'':>15}{'warm':>7}")
    print(f"{'':48}" + "    req     KB    p95" * 3)
    ref = None
    for bits in (8, 10, 12, 14):
        out = os.path.join(WORK, f"out-b{bits}")
        shutil.rmtree(out, ignore_errors=True)
        B.build(new_files, out, None, valids, contexts, bits=bits, formats=("static",), sources=[B.cpython_pointer(NEW)])
        d = os.path.join(out, "static")
        by = tree_size(d)
        ms = [run_queries(lambda: S.Static(S.Dir(d)), sample, m) for m in ("cold", "hot", "warm")]
        ref = ref or ms[0][4]
        assert all(m[4] == ref for m in ms), "the shard layouts disagree"
        row(f"static, 2^{bits} post shards", sum(x[0] for x in by.values()), sum(x[1] for x in by.values()), sum(x[2] for x in by.values()), ms)
    for page in (1024, 4096):
        out = os.path.join(WORK, f"out-p{page}")
        shutil.rmtree(out, ignore_errors=True)
        B.build(new_files, out, None, valids, contexts, page=page, formats=("sqlite",), sources=[B.cpython_pointer(NEW)])
        p = os.path.join(out, "index.sqlite")
        raw = os.path.getsize(p)
        with open(p, "rb") as f:
            gz = len(gzip.compress(f.read(), 9))
        for ra in (False, True):
            ms = [run_queries(lambda: S.SqlitePages(S.Dir(out), readahead=ra), sample, m) for m in ("cold", "hot", "warm")]
            assert all(m[4] == ref for m in ms), "SQLite disagrees with the shards"
            row(f"sqlite, page {page}{', read-ahead' if ra else ''}", 1, raw, gz, ms)
    print("all formats gave the same answers on every query")
    if http:
        st, rg = http.split(",")
        for label, make in (("static 2^12, http.server", lambda: S.Static(S.Http(st + "/out-b12/static"))),
                            ("sqlite 1024, serve.py", lambda: S.SqlitePages(S.Http(rg + "/out-p1024")))):
            for mode in ("cold", "hot", "warm"):
                t = time.time()
                m = run_queries(make, sample, mode)
                assert m[4] == ref, "HTTP answers differ"
                print(f"  {label:26}{mode:5} requests {m[0]:5.1f}, bytes {m[2] / 1e3:6.1f} KB (p95 {m[3] / 1e3:.1f}); "
                      f"{(time.time() - t) / len(sample) * 1e3:.1f} ms per query", flush=True)


def main(argv):
    what = set(argv) or {"quality", "files", "sizes", "incremental"}
    os.makedirs(WORK, exist_ok=True)
    if "tune" in what:
        return tune()
    new_files = changed = None
    if "files" in what:
        files_layer()
    if what & {"quality", "sizes", "formats"}:
        if "quality" in what:
            new_files, changed = quality()
        else:
            new_files, old_files = corpus(NEW, "3.15"), corpus(OLD, "3.10")
            changed = pairs(B.State(new_files), old_files, "hash")
    if "sizes" in what:
        sizes(new_files, changed)
    if "incremental" in what:
        incremental(new_files or corpus(NEW, "3.15"))
    if "formats" in what:
        formats(new_files, changed, argv[argv.index("http") + 1] if "http" in argv else None)
    log("done")


if __name__ == "__main__":
    main(sys.argv[1:])
