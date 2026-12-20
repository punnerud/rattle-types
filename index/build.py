"""Build the lookup index of a source tree: a SQLite file and a sharded static layout, both for a static web server.

    python3 -I -m index.build SRC_ROOT OUT_DIR [--version 3.15] [--prior PRIOR.json] [--lock LOCK --lock-base DIR]
                                              [--bits 12] [--page 1024]

Parses only; never imports or runs the indexed code. Standard library only.
"""
import argparse
import collections
import gzip
import json
import os
import sqlite3
import sys
import time

from . import features as X
from . import store as S
from . import validate as V

SKIP_DIRS = {"test", "tests", "idle_test", "site-packages", "__pycache__", "lib-dynload"}


def scan(root, version, language="python", licence="unknown", skip_dirs=SKIP_DIRS):
    """One record per function of every .py file below root, in path order."""
    out = []
    for d, ds, fs in os.walk(root):
        ds[:] = sorted(x for x in ds if x not in skip_dirs)
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            p = os.path.join(d, f)
            try:
                with open(p, "rb") as fh:
                    tree = X.parse(fh.read())
            except (SyntaxError, ValueError):
                continue
            out += records(tree, os.path.relpath(p, root).replace(os.sep, "/"), version, language, licence)
    return out


def records(tree, path, version, language="python", licence="unknown"):
    out = []
    for q, fn in X.functions(tree):
        locs = X.local_names(fn)
        out.append({"path": path, "qualname": q, "line": fn.lineno, "end_line": fn.end_lineno,
                    "language": language, "language_version": version, "licence": licence,
                    "hash": X.exact_hash(fn), "shape": X.shape_hash(fn, locs), "nodes": X.nodes(fn),
                    "feats": X.features(fn, locs)})
    return out


def package_of(path):
    return path.split("/", 1)[0].removesuffix(".py")


def order(recs, prior=None):
    """The hot tier: functions of the most used packages first. `prior` maps package -> weight (package downloads
    as the starting prior; accepted borrows later). Without a prior the order is by path. It changes ids and file
    layout only, never a score or a result."""
    prior = prior or {}
    return sorted(recs, key=lambda r: (-prior.get(package_of(r["path"]), 0), r["path"], r["line"], r["qualname"]))


def fingerprints(recs):
    """Document frequency over all features of the corpus, then up to FP_SIZE spread features per function."""
    df = collections.Counter(h for r in recs for h in r["feats"])
    rank = lambda h: (X.bucket(df[h]), h)
    for r in recs:
        r["fp"] = X.spread(r["feats"], rank)
    return df


def postings(recs, df):
    """feature hash -> (df, [(function id, rank 1..50)]), for the features that some fingerprint stores."""
    post = {}
    for fid, r in enumerate(recs):
        for k, h in enumerate(r["fp"], 1):
            post.setdefault(h, (df[h], []))[1].append((fid, k))
    return post


def header(recs, post, sketch_bits, bits, block, **extra):
    return {"format": S.FORMAT, "features": X.FORMAT, "functions": len(recs), "stored_features": len(post),
            "fp_size": X.FP_SIZE, "sketch_bits": sketch_bits, "post_bits": bits, "block": block, **extra}


def write_static(out, recs, post, sketch, head, valids, contexts):
    """The sharded layout. Every shard file is written, empty ones too, so a missing file is an error, not 'none'."""
    os.makedirs(out, exist_ok=True)
    bits, block = head["post_bits"], head["block"]
    shards = collections.defaultdict(list)
    for h in sorted(post):
        shards[S.prefix(h, bits)].append(h)
    os.makedirs(os.path.join(out, "post"), exist_ok=True)
    for p in range(1 << bits):
        buf = bytearray()
        for h in shards.get(p, ()):
            buf += S.pack_posting(h, *post[h])
        S.write_gz(os.path.join(out, "post", S.shard_name(p, bits)), bytes(buf))
    os.makedirs(os.path.join(out, "fn"), exist_ok=True)
    for b in range(0, len(recs), block):
        S.write_gz(os.path.join(out, "fn", "%d.json.gz" % (b // block)),
                   json.dumps([S.public(r, fid) for fid, r in enumerate(recs[b:b + block], b)],
                              separators=(",", ":")).encode())
    ex = collections.defaultdict(bytearray)
    for kind, field in ((0, "hash"), (1, "shape")):
        groups = collections.defaultdict(list)
        for fid, r in enumerate(recs):
            groups[r[field]].append(fid)
        for h in sorted(groups):
            ex[S.prefix(h, S.EXACT_BITS)] += S.pack_exact(kind, h, groups[h])
    os.makedirs(os.path.join(out, "exact"), exist_ok=True)
    for p in range(1 << S.EXACT_BITS):
        S.write_gz(os.path.join(out, "exact", S.shard_name(p, S.EXACT_BITS)), bytes(ex.get(p, b"")))
    vs = collections.defaultdict(list)
    for v in valids:
        vs[S.prefix(v["hash"], S.VALID_BITS)].append(S.public_valid(v, contexts))
    os.makedirs(os.path.join(out, "valid"), exist_ok=True)
    for p in range(1 << S.VALID_BITS):
        S.write_gz(os.path.join(out, "valid", S.shard_name(p, S.VALID_BITS)).replace(".bin", ".json"),
                   json.dumps(vs.get(p, []), separators=(",", ":"), sort_keys=True).encode())
    S.write_gz(os.path.join(out, "hot.bin.gz"), S.pack_hot(head, sketch))


def write_sqlite(path, recs, post, sketch, head, valids, contexts, page=1024):
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA page_size={page}")
    db.executescript(S.SCHEMA)
    db.execute("INSERT INTO meta VALUES ('header', ?)", (json.dumps(head, sort_keys=True),))
    db.execute("INSERT INTO meta VALUES ('sketch', ?)", (sketch,))
    ids = {h: i for i, h in enumerate(sorted(post))}
    db.executemany("INSERT INTO feature VALUES (?,?,?)", ((h, ids[h], post[h][0]) for h in sorted(post)))
    db.executemany("INSERT INTO hit VALUES (?,?,?)",
                   ((ids[h], fid, k) for h in sorted(post) for fid, k in post[h][1]))
    db.executemany("INSERT INTO function VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   ((fid, r["path"], r["qualname"], r["line"], r["end_line"], r["language"], r["language_version"],
                     r["licence"], r["hash"], r["shape"], r["nodes"]) for fid, r in enumerate(recs)))
    db.executemany("INSERT INTO validation VALUES (?,?,?,?,?,?,?,?)",
                   ((v["hash"], v["context"], v["checker"], v["checker_version"], v["result"], v["proof_hash"],
                     v["proof_at"], v["note"]) for v in valids))
    db.executemany("INSERT INTO context VALUES (?,?)", ((h, json.dumps(c, sort_keys=True)) for h, c in contexts.items()))
    db.commit()
    db.execute("VACUUM")
    db.close()


def write_records(path, recs):
    """The full records with their fingerprints (feature hashes, rank order): the build's output, not fetched by
    queries."""
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as f:
        for fid, r in enumerate(recs):
            f.write(json.dumps({**S.public(r, fid), "fingerprint": [h.hex() for h in r["fp"]]},
                               separators=(",", ":")) + "\n")


def build(recs, out, prior=None, valids=(), contexts=None, bits=12, page=1024, sketch_bits=None, formats=("sqlite", "static")):
    recs = order(recs, prior)
    df = fingerprints(recs)
    post = postings(recs, df)
    sketch_bits = sketch_bits or S.sketch_bits_for(len(post))
    sketch = S.make_sketch(post, sketch_bits)
    head = header(recs, post, sketch_bits, bits, S.BLOCK, prior="none" if not prior else "package weights")
    os.makedirs(out, exist_ok=True)
    if "static" in formats:
        write_static(os.path.join(out, "static"), recs, post, sketch, head, valids, contexts or {})
    if "sqlite" in formats:
        write_sqlite(os.path.join(out, "index.sqlite"), recs, post, sketch, head, valids, contexts or {}, page)
    if "records" in formats:
        write_records(os.path.join(out, "records.jsonl.gz"), recs)
    return recs, df, post


def main(argv):
    ap = argparse.ArgumentParser(prog="python3 -I -m index.build")
    ap.add_argument("root")
    ap.add_argument("out")
    ap.add_argument("--version", default="%d.%d" % sys.version_info[:2], help="language version of the source")
    ap.add_argument("--prior", help="JSON {package: weight}; package downloads as the starting prior")
    ap.add_argument("--lock", action="append", default=[], help="a pyport lock file whose results become validations")
    ap.add_argument("--lock-base", default=".", help="directory that the lock's file names are relative to")
    ap.add_argument("--test-rows", action="store_true", help="add clearly marked test validations")
    ap.add_argument("--bits", type=int, default=12, help="posting shards: 2**bits files")
    ap.add_argument("--page", type=int, default=1024, help="SQLite page size")
    a = ap.parse_args(argv)
    t0 = time.time()
    recs = scan(a.root, a.version)
    prior = json.load(open(a.prior)) if a.prior else None
    valids, contexts = [], {}
    for lock in a.lock:
        v, c = V.from_lock(lock, a.lock_base)
        valids += v
        contexts.update(c)
    if a.test_rows:
        v, c = V.test_rows(recs)
        valids += v
        contexts.update(c)
    recs, df, post = build(recs, a.out, prior, valids, contexts, a.bits, a.page,
                           formats=("sqlite", "static", "records"))
    print(f"{len(recs)} functions, {len(df)} distinct features, {len(post)} stored, {len(valids)} validations; "
          f"{time.time() - t0:.0f} s")


if __name__ == "__main__":
    main(sys.argv[1:])
