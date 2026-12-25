"""Build the lookup index of a source tree: a sharded static layout and a SQLite file, both for a static web server.

    python3 -I index/run.py build SRC_ROOT OUT_DIR [--version 3.15] [--prior PRIOR.json] [--bits 12] [--page 1024]
                                  [--repo URL --commit HASH --ref TAG --prefix Lib/ | --cpython]
                                  [--lock LOCK --lock-base DIR] [--survey RESULTS.jsonl --sample SAMPLE.json]
    python3 -I index/run.py update OUT_DIR SRC_ROOT PATH      # add or replace the functions of one file; or --remove

Parses only; never imports or runs the indexed code. Standard library only. The index holds no source text: each
record points at where the code lives (`pointer`) and carries hashes of it.

The build's state (`State`) holds every record with all of its features. `State.shard(name)` gives the bytes of
one file of the static layout. A full build writes every file; an update changes the state for one source file,
learns which shard files that touches, and writes only those, through the same `shard`. So an updated layout is
byte for byte what a full build of the same content writes (tested).
"""
import argparse
import collections
import gzip
import json
import os
import pickle
import re
import sqlite3
import sys
import time

from . import coretree as C
from . import features as X
from . import store as S
from . import validate as V

SKIP_DIRS = {"test", "tests", "idle_test", "site-packages", "__pycache__", "lib-dynload"}
CPYTHON = "https://github.com/python/cpython"


# ---------------------------------------------------------------- reading sources

def file_entry(src, path, version, source=0, language="python", licence="unknown"):
    """One source file: its git blob hash and one record per function that has a checking tree. None if it does
    not parse. `failed` names the functions whose lowering raised: they are not indexed."""
    try:
        ds, failed = C.describe(src)
    except (SyntaxError, ValueError):
        return None
    blob = C.blob_hash(src)
    fns = [{"path": path, "qualname": d["qualname"], "line": d["line"], "end_line": d["end_line"],
            "language": language, "language_version": version, "licence": licence, "hash": d["hash"],
            "shape": d["shape"], "nodes": d["nodes"], "anchor": d["anchor"], "blob": blob, "source": source,
            "unit": int(d["unit"]), "feats": d["feats"]} for d in ds]
    assert len(fns) <= S.SLOT, f"{path}: more than {S.SLOT} functions in one file"
    return {"path": path, "blob": blob, "source": source, "fns": fns, "failed": failed}


def scan(root, version, source=0, skip_dirs=SKIP_DIRS, prefix="", **kw):
    """The file entries of every .py file below root, in path order. prefix: put before every path."""
    out = []
    for d, ds, fs in os.walk(root):
        ds[:] = sorted(x for x in ds if x not in skip_dirs)
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            p = os.path.join(d, f)
            with open(p, "rb") as fh:
                e = file_entry(fh.read(), prefix + os.path.relpath(p, root).replace(os.sep, "/"), version, source, **kw)
            if e is not None:
                out.append(e)
    return out


def cpython_pointer(root):
    """The pointer of a CPython standard library folder, DERIVED from its version: the release tag of that
    version in the CPython repository. Nothing is looked up online, so the commit hash of the tag is not known
    here (None), and nothing says that the installed files are the tag's files: a packager may have patched
    them. The git blob hash of each file is what a reader can compare with the repository."""
    root = os.path.realpath(root)
    full = None
    if root == os.path.realpath(__import__("sysconfig").get_paths()["stdlib"]):
        v = sys.version_info
        level = {"alpha": "a", "beta": "b", "candidate": "rc", "final": ""}[v.releaselevel]
        full = "%d.%d.%d%s" % (v[0], v[1], v[2], level + str(v.serial) if level else "")
    else:
        m = re.search(r"lib/python(\d+\.\d+)$", root)
        h = os.path.join(root, "..", "..", "include", "python" + m[1], "patchlevel.h") if m else ""
        if m and os.path.exists(h):
            with open(h, encoding="utf-8") as f:
                got = re.search(r'#define\s+PY_VERSION\s+"([^"+]+)', f.read())
            full = got[1] if got else None
    if full is None:
        return None
    return {"repo": CPYTHON, "ref": "v" + full, "commit": None, "prefix": "Lib/", "derived":
            f"derived from the installed version {full}: the release tag of that version; the tag's commit hash "
            f"and the equality of the installed files with the tag were not checked (nothing was read online)"}


def package_of(path):
    return path.split("/", 1)[0].removesuffix(".py")


def order(files, prior=None):
    """The hot tier: files of the most used packages first. `prior` maps package -> weight (package downloads as
    the starting prior; accepted borrows later). Without a prior the order is by path. It changes ids and file
    layout only, never a score or a result."""
    prior = prior or {}
    return sorted(files, key=lambda f: (-prior.get(package_of(f["path"]), 0), f["path"]))


# ---------------------------------------------------------------- the state of a build

class State:
    """Everything a build knows. Function ids are `slot * SLOT + index`: the slot is the file's number, the index
    the function's place in the file. A fresh build numbers the files in `order`; an update keeps the slots, so
    replacing a file moves no other function's id, and a new file takes the next free slot."""

    def __init__(self, files, prior=None, valids=(), contexts=None, bits=12, sketch_bits=None, slots=None,
                 sources=(), block=S.BLOCK):
        self.bits, self.fixed_sketch_bits, self.block = bits, sketch_bits, block
        self.prior = "none" if not prior else "package weights"
        self.sources = list(sources)
        seen = {}
        for v in valids:                                # one row per key; the first stands
            seen.setdefault((v["hash"], v["context"], v["checker"], v["checker_version"]), v)
        self.valids, self.contexts = sorted(seen.values(), key=lambda v: (v["hash"], v["context"], v["checker"], v["checker_version"])), dict(contexts or {})
        if slots is None:
            slots = {f["path"]: i for i, f in enumerate(order(files, prior))}
        assert len(set(slots.values())) == len(slots) and all(f["path"] in slots for f in files)
        self.files = {slots[f["path"]]: f for f in files}
        self.slots = {f["path"]: slots[f["path"]] for f in files}
        self.recs = {}
        for slot, f in sorted(self.files.items()):
            for i, r in enumerate(f["fns"]):
                self.recs[slot * S.SLOT + i] = r
        self.df = collections.Counter(h for r in self.recs.values() for h in r["feats"])
        for r in self.recs.values():
            r["fp"] = X.spread(r["feats"], self.rank)
        self.post = {}
        for fid in sorted(self.recs):
            for k, h in enumerate(self.recs[fid]["fp"], 1):
                self.post.setdefault(h, {})[fid] = k
        self.ex = {}                                    # (kind, hash) -> set of ids
        for fid, r in self.recs.items():
            self._exact(fid, r, True)
        self.blobs = {}                                 # blob -> set of slots
        for slot, f in self.files.items():
            self.blobs.setdefault(f["blob"], set()).add(slot)
        self._groups = None

    def rank(self, h):
        return X.bucket(self.df[h]), h

    def _exact(self, fid, r, add):
        for kind, field in S.EXACT_KINDS:
            key = kind, r[field]
            if add:
                self.ex.setdefault(key, set()).add(fid)
            else:
                self.ex[key].discard(fid)
                if not self.ex[key]:
                    del self.ex[key]

    # ---- what the files of the layout hold
    def sketch_bits(self):
        return self.fixed_sketch_bits or S.sketch_bits_for(len(self.post))

    def posting(self, h):
        return self.df[h], sorted(self.post[h].items())

    def head(self):
        return {"format": S.FORMAT, "features": C.FEATURES, "key": "core-tree " + C.TREE_FORMAT, "rules": C.rules(),
                "functions": len(self.recs), "stored_features": len(self.post), "fp_size": X.FP_SIZE,
                "sketch_bits": self.sketch_bits(), "post_bits": self.bits, "block": self.block, "slot": S.SLOT,
                "prior": self.prior}

    def sketch(self):
        return S.make_sketch({h: (self.df[h], None) for h in self.post}, self.sketch_bits())

    def meta(self):
        """Small and read by every client: the formats, the rules version, and the sources that records point
        into. No counts, so it changes only when a source does."""
        return {"format": S.FORMAT, "key": "core-tree " + C.TREE_FORMAT, "rules": C.rules(), "anchor":
                "sha256 of the bytes of the function's lines, first decorator line to last line, line ends included",
                "blob": "git blob hash (sha1) of the file", "exact_bits": S.EXACT_BITS, "valid_bits": S.VALID_BITS,
                "file_bits": S.FILE_BITS, "block": self.block, "slot": S.SLOT, "sources": self.sources}

    def groups(self):
        """shard name -> the keys in it, for the three kinds of shard that are grouped by a hash prefix."""
        if self._groups is None:
            g = collections.defaultdict(set)
            for h in self.post:
                g[S.post_name(h, self.bits)].add(h)
            for key in self.ex:
                g[S.exact_name(key[1])].add(key)
            for b in self.blobs:
                g[S.file_name(b)].add(b)
            self._groups = g
        return self._groups

    def names(self):
        """Every file of the static layout. All prefix shards exist, empty ones too, so that a missing file is an
        error and not 'none'. The function blocks exist where functions do."""
        out = ["hot.bin.gz", "meta.json.gz"]
        out += ["post/" + S.shard_name(p, self.bits) for p in range(1 << self.bits)]
        out += ["exact/" + S.shard_name(p, S.EXACT_BITS) for p in range(1 << S.EXACT_BITS)]
        out += ["file/" + S.shard_name(p, S.FILE_BITS) for p in range(1 << S.FILE_BITS)]
        out += ["valid/" + S.shard_name(p, S.VALID_BITS).replace(".bin", ".json") for p in range(1 << S.VALID_BITS)]
        out += ["fn/%d.json.gz" % b for b in sorted({fid // self.block for fid in self.recs})]
        return out

    def shard(self, name):
        """The stored bytes of one file of the layout."""
        kind = name.split("/")[0]
        keys = self.groups().get(name, ())
        if name == "hot.bin.gz":
            data = S.pack_hot(self.head(), self.sketch())
        elif name == "meta.json.gz":
            data = json.dumps(self.meta(), separators=(",", ":"), sort_keys=True).encode()
        elif kind == "post":
            data = b"".join(S.pack_posting(h, *self.posting(h)) for h in sorted(keys))
        elif kind == "exact":
            data = b"".join(S.pack_exact(k, h, sorted(self.ex[k, h])) for k, h in sorted(keys))
        elif kind == "file":
            data = b"".join(S.pack_file(b, [(self.files[s]["source"], s, self.files[s]["path"]) for s in sorted(self.blobs[b])],
                                        [r["hash"] for r in self.files[min(self.blobs[b])]["fns"]]) for b in sorted(keys))
        elif kind == "valid":
            rows = [S.public_valid(v, self.contexts) for v in self.valids if S.valid_name(v["hash"]) == name]
            data = json.dumps(rows, separators=(",", ":"), sort_keys=True).encode()
        elif kind == "fn":
            b = int(name[3:].split(".")[0])
            data = json.dumps([S.public(self.recs[fid], fid) for fid in range(b * self.block, (b + 1) * self.block)
                               if fid in self.recs], separators=(",", ":")).encode()
        else:
            raise KeyError(name)
        return S.gz(data)

    # ---- one file added, replaced or removed
    def replace(self, path, entry):
        """Put `entry` (from `file_entry`, or None to remove the file) in the place of what the state holds for
        `path`. Returns the names of the layout's files whose bytes may have changed, and those that are gone."""
        g = self.groups()
        dirty, gone = {"hot.bin.gz"}, set()
        slot = self.slots.get(path)
        old = self.files.get(slot) if slot is not None else None
        if slot is None:
            if entry is None:
                return set(), set()
            slot = max(self.files, default=-1) + 1
        base = slot * S.SLOT
        old_fns = old["fns"] if old else []
        new_fns = entry["fns"] if entry else []
        before = {}                                      # feature -> its df before
        for r in old_fns + new_fns:
            for h in r["feats"]:
                before.setdefault(h, self.df.get(h, 0))
        # 1. the old records leave
        for i, r in enumerate(old_fns):
            fid = base + i
            self._unpost(fid, r, g, dirty)
            self._exact(fid, r, False)
            for kind, field in S.EXACT_KINDS:
                self._regroup(g, S.exact_name(r[field]), (kind, r[field]), (kind, r[field]) in self.ex, dirty)
            del self.recs[fid]
            for h in r["feats"]:
                self.df[h] -= 1
                if not self.df[h]:
                    del self.df[h]
        if old:
            self.blobs[old["blob"]].discard(slot)
            if not self.blobs[old["blob"]]:
                del self.blobs[old["blob"]]
            self._regroup(g, S.file_name(old["blob"]), old["blob"], old["blob"] in self.blobs, dirty)
            del self.files[slot], self.slots[path]
        # 2. the new ones arrive
        for r in new_fns:
            for h in r["feats"]:
                self.df[h] += 1
        if entry:
            self.files[slot], self.slots[path] = entry, slot
            self.blobs.setdefault(entry["blob"], set()).add(slot)
            self._regroup(g, S.file_name(entry["blob"]), entry["blob"], True, dirty)
        # 3. document frequencies moved: a stored df is rewritten, and where a feature changed its rarity
        #    bucket, every function that has it picks its fingerprint again
        moved = {h for h, n in before.items() if self.df.get(h, 0) != n}
        crossed = {h for h in moved if X.bucket(before[h]) != X.bucket(self.df.get(h, 0))}
        for h in moved:
            if h in self.post:
                dirty.add(S.post_name(h, self.bits))
        again = [fid for fid, r in self.recs.items() if not crossed.isdisjoint(r["feats"])] if crossed else []
        for fid in again:
            r = self.recs[fid]
            fp = X.spread(r["feats"], self.rank)
            if fp != r["fp"]:
                self._unpost(fid, r, g, dirty)
                r["fp"] = fp
                self._post(fid, r, g, dirty)
        for i, r in enumerate(new_fns):
            fid = base + i
            r["fp"] = X.spread(r["feats"], self.rank)
            self.recs[fid] = r
            self._post(fid, r, g, dirty)
            self._exact(fid, r, True)
            for kind, field in S.EXACT_KINDS:
                self._regroup(g, S.exact_name(r[field]), (kind, r[field]), True, dirty)
        # 4. the function blocks of this slot
        blocks = lambda n: {"fn/%d.json.gz" % ((base + i) // self.block) for i in range(n)}
        dirty |= blocks(len(new_fns))
        gone |= blocks(len(old_fns)) - blocks(len(new_fns))
        return dirty, gone

    def _regroup(self, g, name, key, present, dirty):
        (g[name].add if present else g[name].discard)(key)
        dirty.add(name)

    def _unpost(self, fid, r, g, dirty):
        for h in r["fp"]:
            del self.post[h][fid]
            name = S.post_name(h, self.bits)
            if not self.post[h]:
                del self.post[h]
                g[name].discard(h)
            dirty.add(name)

    def _post(self, fid, r, g, dirty):
        for k, h in enumerate(r["fp"], 1):
            self.post.setdefault(h, {})[fid] = k
            name = S.post_name(h, self.bits)
            g[name].add(h)
            dirty.add(name)

    # ---- kept between runs
    def save(self, path):
        self._groups = None
        with open(path, "wb") as f:
            pickle.dump(self, f, protocol=5)

    @staticmethod
    def load(path):
        with open(path, "rb") as f:                      # the builder's own file, never a served or fetched one
            return pickle.load(f)


# ---------------------------------------------------------------- writing

def write_static(out, state, names=None, gone=()):
    """Write the files `names` of the layout (all of them by default) and delete `gone`. A file that already has
    the bytes it should have is left alone. Returns the number of files whose bytes were written."""
    for d in ("post", "fn", "exact", "valid", "file"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    names = state.names() if names is None else sorted(names)
    written = 0
    for name in names:
        p, data = os.path.join(out, name), state.shard(name)
        if os.path.exists(p):
            with open(p, "rb") as f:
                if f.read() == data:
                    continue
        with open(p, "wb") as f:
            f.write(data)
        written += 1
    for name in gone:
        os.remove(os.path.join(out, name))
    return written


def write_sqlite(path, state, page=1024):
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA page_size={page}")
    db.executescript(S.SCHEMA)
    db.execute("INSERT INTO meta VALUES ('header', ?)", (json.dumps(state.head(), sort_keys=True),))
    db.execute("INSERT INTO meta VALUES ('sketch', ?)", (state.sketch(),))
    post = sorted(state.post)
    ids = {h: i for i, h in enumerate(post)}
    db.executemany("INSERT INTO feature VALUES (?,?,?)", ((h, ids[h], state.df[h]) for h in post))
    db.executemany("INSERT INTO hit VALUES (?,?,?)", ((ids[h], fid, k) for h in post for fid, k in sorted(state.post[h].items())))
    db.executemany("INSERT INTO function VALUES (%s)" % ",".join("?" * (1 + len(S.FN_FIELDS))),
                   ((fid, *(r[k] for k in S.FN_FIELDS)) for fid, r in sorted(state.recs.items())))
    db.executemany("INSERT INTO validation VALUES (?,?,?,?,?,?,?,?,?)",
                   ((v["hash"], v["context"], v["checker"], v["checker_version"], v["result"], v["proof_hash"],
                     v["proof_at"], v["note"], json.dumps(v["detail"], sort_keys=True)) for v in state.valids))
    db.executemany("INSERT INTO context VALUES (?,?)", ((h, json.dumps(c, sort_keys=True)) for h, c in state.contexts.items()))
    db.commit()
    db.execute("VACUUM")
    db.close()


def write_records(path, state):
    """The full records with their fingerprints (feature hashes, rank order): the build's output, not fetched by
    queries."""
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as f:
        for fid, r in sorted(state.recs.items()):
            f.write(json.dumps({**S.public(r, fid), "fingerprint": [h.hex() for h in r["fp"]]},
                               separators=(",", ":")) + "\n")


def build(files, out, prior=None, valids=(), contexts=None, bits=12, page=1024, sketch_bits=None,
          formats=("sqlite", "static"), slots=None, sources=(), block=S.BLOCK):
    state = State(files, prior, valids, contexts, bits, sketch_bits, slots, sources, block)
    os.makedirs(out, exist_ok=True)
    if "static" in formats:
        write_static(os.path.join(out, "static"), state)
    if "sqlite" in formats:
        write_sqlite(os.path.join(out, "index.sqlite"), state, page)
    if "records" in formats:
        write_records(os.path.join(out, "records.jsonl.gz"), state)
    if "state" in formats:
        state.save(os.path.join(out, "state.pickle"))
    return state


def audit(out, state):
    """The names of the files under out/static that are not what the state says they are: other bytes, missing,
    or there without a reason (a stale file). Empty: the layout is exactly a full build of the state."""
    static = os.path.join(out, "static")
    want = set(state.names())
    have = {os.path.relpath(os.path.join(d, f), static).replace(os.sep, "/") for d, _, fs in os.walk(static) for f in fs}
    bad = sorted(want ^ have)
    for name in sorted(want & have):
        with open(os.path.join(static, name), "rb") as f:
            if f.read() != state.shard(name):
                bad.append(name)
    return bad


def update(out, path, entry, state=None, replace=State.replace):
    """Add, replace (entry) or remove (None) the functions of one source file in the static layout at
    out/static. Only the files that the change can touch are worked out again, and of those only the ones whose
    bytes differ are written. Returns (state, files written, files deleted)."""
    state = state or State.load(os.path.join(out, "state.pickle"))
    dirty, gone = replace(state, path, entry)
    n = write_static(os.path.join(out, "static"), state, dirty, gone)
    return state, n, len(gone)


def main(argv):
    ap = argparse.ArgumentParser(prog="python3 -I index/run.py build")
    ap.add_argument("root")
    ap.add_argument("out")
    ap.add_argument("--version", default="%d.%d" % sys.version_info[:2], help="language version of the source")
    ap.add_argument("--prior", help="JSON {package: weight}; package downloads as the starting prior")
    ap.add_argument("--repo", help="repository URL that the records point into")
    ap.add_argument("--commit", help="full commit hash of the source tree")
    ap.add_argument("--ref", help="tag or branch, if the commit is not known")
    ap.add_argument("--prefix", default="", help="path of SRC_ROOT inside the repository, such as Lib/")
    ap.add_argument("--cpython", action="store_true", help="SRC_ROOT is a CPython standard library: derive the pointer from its version")
    ap.add_argument("--lock", action="append", default=[], help="a pyport lock file whose results become validations")
    ap.add_argument("--lock-base", default=".", help="directory that the lock's file names are relative to")
    ap.add_argument("--survey", help="survey results (JSON lines) whose rows become validations; needs --sample")
    ap.add_argument("--sample", help="the sample file that names the survey's functions and their text hashes")
    ap.add_argument("--bits", type=int, default=12, help="posting shards: 2**bits files")
    ap.add_argument("--page", type=int, default=1024, help="SQLite page size")
    a = ap.parse_args(argv)
    t0 = time.time()
    source = cpython_pointer(a.root) if a.cpython else None
    if source is None:
        source = {"repo": a.repo, "ref": a.ref, "commit": a.commit, "prefix": a.prefix,
                  "derived": None if a.commit else "no commit was given: the pointer is not pinned"}
    files = scan(a.root, a.version)
    prior = json.load(open(a.prior)) if a.prior else None
    valids, contexts = [], {}
    for lock in a.lock:
        v, c = V.from_lock(lock, a.lock_base)
        valids += v
        contexts.update(c)
    if a.survey:
        v, c, skipped = V.from_survey(a.survey, a.sample, a.root)
        valids += v
        contexts.update(c)
        print(f"survey: {len(v)} rows taken, {len(skipped)} skipped" + "".join(f"\n  {s}" for s in skipped[:10]))
    state = build(files, a.out, prior, valids, contexts, a.bits, a.page, formats=("sqlite", "static", "records", "state"),
                  sources=[source])
    failed = sum(len(f["failed"]) for f in files)
    print(f"{len(files)} files, {len(state.recs)} functions ({failed} without a tree, not indexed), {len(state.df)} "
          f"distinct features, {len(state.post)} stored, {len(valids)} validations; {time.time() - t0:.0f} s")


def main_update(argv):
    ap = argparse.ArgumentParser(prog="python3 -I index/run.py update")
    ap.add_argument("out")
    ap.add_argument("root")
    ap.add_argument("path", help="the file, relative to SRC_ROOT")
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args(argv)
    t0 = time.time()
    state = State.load(os.path.join(a.out, "state.pickle"))
    entry = None
    if not a.remove:
        old = state.files.get(state.slots.get(a.path))
        some = old or next(iter(state.files.values()))
        version = (some["fns"][0]["language_version"] if some["fns"] else "%d.%d" % sys.version_info[:2])
        with open(os.path.join(a.root, a.path), "rb") as f:
            entry = file_entry(f.read(), a.path, version, some["source"])
        if entry is None:
            sys.exit(f"{a.path} does not parse; nothing changed")
    state, n, gone = update(a.out, a.path, entry, state)
    state.save(os.path.join(a.out, "state.pickle"))
    print(f"{a.path}: {len(entry['fns']) if entry else 0} functions now; {n} files of {len(state.names())} written, "
          f"{gone} deleted; {time.time() - t0:.1f} s. index.sqlite and records.jsonl.gz are NOT updated: rebuild them.")


if __name__ == "__main__":
    main(sys.argv[1:])
