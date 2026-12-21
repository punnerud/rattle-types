"""Ask the index about one function: similar functions (by fingerprint) and, separately, its validations (by the
core-tree hash of its checking tree; see coretree.py).

    python3 -I -m index.query FILE NAME [--index DIR_OR_URL] [--sqlite] [--context HEX]
    python3 -I -m index.query - [NAME] < source.py

The index is a directory or an http://127.0.0.1 URL that holds `static/` and `index.sqlite` (as `index.build`
writes them). Parses the query source only; never runs it. The output is a few lines, meant for an LLM.
"""
import argparse
import collections
import math
import os
import sys

from . import coretree as C
from . import features as X
from . import store as S
from . import validate as V

Q0, Q1 = 4, 10          # features read first, and at most
WEAK = 0.5              # best score below this share of what was read: read up to Q1


class Memory:
    """The lookups over a build held in memory (for measurements without files)."""

    def __init__(self, state):
        self.recs, self.head = state.recs, (state.head(), state.sketch())
        self.post = {h: state.posting(h) for h in state.post}
        self.byhash, self.byshape, self.v = {}, {}, {}
        for i, r in sorted(state.recs.items()):
            self.byhash.setdefault(r["hash"], []).append(i)
            self.byshape.setdefault(r["shape"], []).append(i)
        for v in state.valids:
            self.v.setdefault(v["hash"], []).append({**v, "context_what": state.contexts.get(v["context"])})

    def header(self):
        return self.head

    def feature(self, h):
        return self.post.get(h)

    def function(self, i):
        return {"id": i, **{k: self.recs[i][k] for k in S.FN_FIELDS}}

    def exact(self, h):
        return self.byhash.get(h, [])

    def shape(self, h):
        return self.byshape.get(h, [])

    def validations(self, h):
        return self.v.get(h, [])


def search(store, feats, q0=Q0, q1=Q1, weak=WEAK):
    """Score functions by the idf of the query's rarest stored features, spread over its statements. Reads q0
    features, and up to q1 when the best score is weak. Returns (ranked [(id, score)], features read, probes)."""
    head, sketch = store.header()
    bits, n = head["sketch_bits"], head["functions"]

    def rank(h):
        b = S.sketch_get(sketch, h, bits)
        return (b, h) if b else None
    order = iter(X.spread(feats, rank, k=len(feats)))
    score, read, probes, mass = collections.Counter(), [], 0, 0.0

    def more(k):
        nonlocal probes, mass
        while len(read) < k and probes < 3 * k:
            h = next(order, None)
            if h is None:
                return
            probes += 1
            p = store.feature(h)
            if p is None:                        # the sketch was wrong for this one: nothing stored
                continue
            df, hits = p
            w = math.log((n + 1) / df)
            read.append(h)
            mass += w
            for fid, _ in hits:
                score[fid] += w

    def best():
        return max(score.values(), default=0.0) / mass if mass else 0.0
    more(q0)
    if best() < weak:
        more(q1)
    ranked = sorted(score.items(), key=lambda x: (-x[1], x[0]))
    return [(i, s / mass) for i, s in ranked], len(read), probes


def one(source, name=None):
    """The description (coretree.describe) of one function of a source text: its core-tree hash, shape hash,
    features and node count. The module around the function is part of what is read: its constants and names."""
    ds, failed = C.describe(source)
    return find(ds, name, failed)


def ask(store, d, top=3, context=None, lookup=V.lookup):
    """d: a function's description. The validations are looked up by d["hash"], the core-tree hash, and by
    nothing else."""
    h, sh, feats, size = d["hash"], d["shape"], d["feats"], d["nodes"]
    ranked, nread, probes = search(store, feats)
    same = store.exact(h)
    renamed = [i for i in store.shape(sh) if i not in same]
    picks = list(dict.fromkeys(same[:1] + renamed[:1] + [i for i, _ in ranked]))[:top]
    scores = dict(ranked)
    out = []
    for i in picks:
        r = store.function(i)
        if r["hash"] == h:
            diff = "the same checking tree"
        elif r["shape"] == sh:
            diff = "same code, other local names"
        else:
            d = r["nodes"] - size
            diff = "%d nodes (%+d)" % (r["nodes"], d)
        out.append((r, scores.get(i, 1.0 if i in same or i in renamed else 0.0), diff))
    valid = V.checked(h, lookup(store, h, context))     # the guard: only rows for exactly this hash
    return {"hash": h, "nodes": size, "features": len(feats), "read": nread, "probes": probes, "similar": out,
            "validations": valid}


def pointer(r, meta):
    """Where a record's code lives: repository, commit or tag, path, lines, and the file's git blob hash."""
    src = (meta or {}).get("sources") or []
    s = src[r["source"]] if r["source"] < len(src) else {}
    at = s.get("commit") or (f"{s['ref']} (a derived pointer, not checked)" if s.get("ref") else "no commit recorded")
    return f"{s.get('repo') or 'no repository recorded'} @ {at}  {s.get('prefix') or ''}{r['path']}:{r['line']}-{r['end_line']}  blob {r['blob'].hex()}"


def render(name, a, meta=None):
    lines = [f"query {name}: {a['nodes']} nodes, core-tree hash {a['hash'].hex()[:16]}"]
    if not a["validations"]:
        lines.append("validation: none for this exact code (similar code below says nothing about validity)")
    for v in a["validations"]:
        w = v.get("context_what") or {}
        env = " ".join(str(w[k]) for k in ("language", "language version") if w.get(k))
        assumes = "; ".join(w.get("assumes", [])[:3])
        lines.append(f"validation by {v['checker']} {str(v['checker_version'])[:24]}, "
                     f"context {v['context'].hex()[:12]} ({env}{'; assumes ' + assumes if assumes else ''})")
        lines.append(f"  {V.says(v)}")
        lines.append(f"  {v['note']}")
    lines.append(f"similar (read {a['read']} of {a['features']} features):")
    if not a["similar"]:
        lines.append("  none found")
    for k, (r, s, diff) in enumerate(a["similar"], 1):
        lines.append(f"  {k}. {r['qualname']}  {r['path']}:{r['line']}-{r['end_line']}  "
                     f"score {s:.2f}  {diff}  [{r['language']} {r['language_version']}]")
        if diff == "the same checking tree":
            lines.append(f"     at {pointer(r, meta)}")
    return "\n".join(lines)


def open_index(where, sqlite=False):
    fetch = (S.Http if where.startswith("http") else S.Dir)
    if sqlite:
        return S.SqlitePages(fetch(where), "index.sqlite")
    return S.Static(fetch(where.rstrip("/") + "/static"))


def find(ds, name, failed=()):
    if name is None and len(ds) == 1:
        return ds[0]
    for d in ds:
        if d["qualname"] == name or (name and d["qualname"].endswith("." + name)) or d["def"].name == name:
            return d
    if name in failed:
        raise SystemExit(f"{name!r} has no checking tree (the lowering failed), so it has no hash to look up")
    raise SystemExit(f"no function {name!r}; there are: {', '.join(d['qualname'] for d in ds[:20])}")


def main(argv):
    ap = argparse.ArgumentParser(prog="python3 -I -m index.query")
    ap.add_argument("file", help="a Python file, or - for stdin")
    ap.add_argument("name", nargs="?", help="the function (qualified name or plain name)")
    ap.add_argument("--index", default=os.environ.get("RT_INDEX", "scratch/index2/out"),
                    help="directory or http://127.0.0.1 URL of a build")
    ap.add_argument("--sqlite", action="store_true", help="read index.sqlite (Range requests) instead of the shards")
    ap.add_argument("--context", help="hex context hash: ask for one exact key")
    ap.add_argument("--bytes", action="store_true", help="also print the requests and bytes fetched")
    a = ap.parse_args(argv)
    src = sys.stdin.buffer.read() if a.file == "-" else open(a.file, "rb").read()
    d = one(src, a.name)
    store = open_index(a.index, a.sqlite)
    ans = ask(store, d, context=bytes.fromhex(a.context) if a.context else None)
    print(render(d["qualname"], ans, store.meta() if hasattr(store, "meta") else None))
    if a.bytes:
        print(f"fetched: {store.f.requests} requests, {store.f.bytes} bytes")


if __name__ == "__main__":
    main(sys.argv[1:])
