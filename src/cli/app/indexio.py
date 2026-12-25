"""The validated-code index, as this tool reads it: a folder or an http(s) URL of the static shard layout
(index/README.md), a small cache for the URL case, and answers that never mistake a failure for "not found".

The words for one function:

    validated            a row for exactly this core-tree hash says that every obligation was proved. `grade` says
                         under which assumptions; `guessed` is true if any was guessed
    partly validated     a row for exactly this hash proved or moved some obligations, not all
    recorded             rows for exactly this hash exist and prove nothing (no obligation, or none settled)
    not found            the index was read and has no row for this hash
    index unreachable    the index could not be read (network, time-out, server error). Says nothing about the code
    index error          the index answered with something that is refused (a missing shard, a row for another
                         hash, a row without its grade). Says nothing about the code
    no index configured  no --index and no environment variable

A similar function is found by fingerprint and is always marked `similar, not validated`: it says where to look,
never that this code is validated (index/README.md).
"""
import gzip
import hashlib
import json
import os
import shutil
import time
import urllib.error
import urllib.request
import zlib

from index import query as Q
from index import store as S
from index import validate as V

from . import info, source

GRADES = V.GRADES
SIMILAR = "similar, not validated"
META = "meta.json.gz"
TTL = 3600                      # seconds that a cached shard is used


class IndexDown(Exception):
    status = "index unreachable"


class IndexBroken(Exception):
    status = "index error"


class DirFetch:
    def __init__(self, root):
        self.root, self.requests, self.cached = root, 0, 0

    def get(self, name):
        self.requests += 1
        try:
            return source.read_bytes(os.path.join(self.root, *name.split("/")))
        except FileNotFoundError:
            raise IndexBroken(f"the index has no file {name}; every shard of the layout must exist") from None
        except OSError as e:
            raise IndexDown(f"{name}: {e.strerror or e}") from None


class HttpFetch:
    """GET from a static server, with files kept in the platform's cache folder for TTL seconds. The meta file is
    fetched on every run and never served from the cache; if it changed, the cached shards of that index go."""

    def __init__(self, base, cache_dir=None, timeout=10.0, ttl=TTL):
        self.base, self.timeout, self.ttl = base.rstrip("/"), timeout, ttl
        self.dir = os.path.join(cache_dir, hashlib.sha256(self.base.encode()).hexdigest()[:16]) if cache_dir else None
        self.requests, self.cached, self.cache_note = 0, 0, ""

    def _path(self, name):
        return os.path.join(self.dir, *name.split("/"))

    def _fresh(self, name):
        if not self.dir or name.endswith(META):
            return None
        try:
            p = self._path(name)
            if time.time() - os.path.getmtime(source.longpath(p)) < self.ttl:
                return source.read_bytes(p)
        except OSError:
            pass
        return None

    def _keep(self, name, data):
        if not self.dir:
            return
        try:
            p = source.longpath(self._path(name))
            if name.endswith(META) and os.path.exists(p) and source.read_bytes(p) != data:
                shutil.rmtree(source.longpath(self.dir), ignore_errors=True)        # another build of the index
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = f"{p}.{os.getpid()}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
        except OSError as e:
            self.cache_note = f"the cache is not used: {e.strerror or e}"
            self.dir = None

    def get(self, name):
        got = self._fresh(name)
        if got is not None:
            self.cached += 1
            return got
        self.requests += 1
        req = urllib.request.Request(f"{self.base}/{name}", headers={"User-Agent": f"{info.NAME}/{info.VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise IndexBroken(f"the index has no file {name} (HTTP 404); every shard of the layout must exist") from None
            raise IndexDown(f"HTTP {e.code} for {name}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise IndexDown(f"{getattr(e, 'reason', None) or e}") from None
        except Exception as e:                                    # http.client's own errors: a cut connection
            raise IndexDown(f"{type(e).__name__}: {e}") from None
        self._keep(name, data)
        return data


def is_url(where):
    return where.lower().startswith(("http://", "https://"))


class Index:
    """One index for one run. `state` is `ok`, or the words above for a failure that holds for every function."""

    def __init__(self, where, cache=True, timeout=10.0, ttl=TTL, env=None):
        self.where, self.state, self.detail, self.meta, self.rules_match = where, "ok", "", None, None
        self.store = self.fetch = None
        if not where:
            self.state = "no index configured"
            self.detail = f"give --index DIR_OR_URL or set {info.ENV_INDEX}"
            return
        try:
            self._open(where, cache, timeout, ttl, env)
        except (IndexDown, IndexBroken) as e:
            self.state, self.detail = e.status, str(e)

    def _open(self, where, cache, timeout, ttl, env):
        env = os.environ if env is None else env
        if is_url(where):
            cdir = None
            if cache:
                cdir = env.get(info.ENV_CACHE) or os.path.join(source.cache_root(env), info.NAME, "index")
            bases = [where.rstrip("/"), where.rstrip("/") + "/static"]
            make = lambda b: HttpFetch(b, cdir, timeout, ttl)
        else:
            if not os.path.isdir(source.longpath(where)):
                raise IndexDown(f"{where}: no such folder")
            bases = [where, os.path.join(where, "static")]
            make = DirFetch
        last = None
        for b in bases:
            f = make(b)
            try:
                raw = f.get(META)
            except IndexBroken as e:
                last = e
                continue
            self.fetch = f
            break
        else:
            raise IndexBroken(f"no {META} at {where} or in its static/ folder: not a static index layout ({last})")
        try:
            self.meta = json.loads(gzip.decompress(raw))
        except (OSError, EOFError, zlib.error, ValueError):
            raise IndexBroken(f"{META} is not a gzip JSON file") from None
        if self.meta.get("format") != S.FORMAT or self.meta.get("key") != V.KEYED:
            raise IndexBroken(f"the index has format {self.meta.get('format')!r} keyed on {self.meta.get('key')!r}; this tool reads {S.FORMAT!r} keyed on {V.KEYED!r}")
        self.store = S.Static(self.fetch)
        self.store.files[META] = gzip.decompress(raw)
        self.rules_match = self.meta.get("rules") == info.build_info()["rules_hash"]

    def header(self):
        out = {"configured": bool(self.where), "where": self.where or None, "state": self.state}
        if self.detail:
            out["detail"] = self.detail
        if self.meta is not None:
            out["rules_match"] = self.rules_match
            if not self.rules_match:
                out["rules_note"] = ("the index was built with other lowering rules than this tool's; a validation is still returned "
                                     "only for an equal core-tree hash, and the same source may hash differently here")
        if self.fetch is not None:
            out["requests"], out["from_cache"] = self.fetch.requests, self.fetch.cached
            if getattr(self.fetch, "cache_note", ""):
                out["cache_note"] = self.fetch.cache_note
        return out

    def _ask(self, fn):
        """Run one read of the index. A failure of the whole index is remembered, so that it is met once."""
        if self.state != "ok":
            return None, {"status": self.state, "detail": self.detail}
        try:
            return fn(), None
        except IndexDown as e:
            self.state, self.detail = e.status, str(e)
            return None, {"status": e.status, "detail": str(e)}
        except IndexBroken as e:
            return None, {"status": e.status, "detail": str(e)}
        except AssertionError as e:                                 # index.validate's guard refused a row
            return None, {"status": "index error", "detail": f"refused: {e}"}
        except (OSError, EOFError, zlib.error, ValueError, KeyError, IndexError, TypeError, StopIteration) as e:
            return None, {"status": "index error", "detail": f"a file of the index could not be read: {type(e).__name__}: {e}"}

    # ---- validations: by the exact hash, and by nothing else
    def lookup(self, h, find=V.lookup, language=None):
        """The block `index` of one function. h: the core-tree hash, 32 bytes. find: the tests' planted faults.
        language: only rows about this language: the same tree in another one has other rules, so it is another claim."""
        rows, bad = self._ask(lambda: V.checked(h, find(self.store, h)))
        if bad:
            return bad
        if language is not None:
            rows = [v for v in rows if language_of(v) == language]
        return block(rows)

    def similar(self, d, top):
        """Up to `top` functions of the index like this one, by fingerprint. d: hash, shape, feats, nodes."""
        got, bad = self._ask(lambda: Q.ask(self.store, d, top=top))
        if bad:
            return [], bad
        out = []
        for r, score, relation in got["similar"]:
            if r["hash"] == d["hash"] and r["language"] != d.get("language", "python"):
                relation = "the same checking tree in another language: no result about yours"
            elif r["hash"] == d["hash"]:
                relation = "the same checking tree: the index knows this code and holds no validation of it"
            out.append({"marker": SIMILAR, "name": r["qualname"], "path": r["path"], "line": r["line"], "end_line": r["end_line"],
                        "score": round(score, 2), "relation": relation, "hash": r["hash"].hex(),
                        "language": r["language"], "language_version": r["language_version"]})
        return out, None

    def records(self, h):
        """Where the index says code with exactly this hash lives: [{name, path, lines, blob, anchor, pointer}]."""
        def go():
            return [(self.store.function(i)) for i in self.store.exact(h)]
        got, bad = self._ask(go)
        if bad:
            return [], bad
        return [{"name": r["qualname"], "path": r["path"], "line": r["line"], "end_line": r["end_line"], "unit": bool(r["unit"]),
                 "blob": r["blob"].hex(), "anchor": r["anchor"].hex(), "pointer": Q.pointer(r, self.meta)} for r in got], None

    def resolve(self, prefix):
        """The full hashes of the index that start with these hex digits (at least 12)."""
        def go():
            pad = bytes.fromhex((prefix + "0" * 64)[:64])
            self.store.exact(pad)
            keys = {h for (kind, h) in self.store.files[("exact", S.exact_name(pad))] if kind == 0}
            keys |= {bytes.fromhex(r["hash"]) for r in json.loads(self.store._file(S.valid_name(pad)))}
            return sorted(h for h in keys if h.hex().startswith(prefix))
        return self._ask(go)


def language_of(v):
    """The language that a row is about. A row that names none is from before the others: Python."""
    return (v.get("detail") or {}).get("language") or (v.get("context_what") or {}).get("language") or "python"


def row(v):
    """One validation row as it is printed. The context is named, and nothing here checks that it is the caller's."""
    d = v["detail"]
    w = v.get("context_what") or {}
    return {"result": v["result"], "grade": d["grade"], "guessed": d["grade"] == "guessed", "counts": d["counts"],
            "settled_by_grade": d["settled_by_grade"], "says": V.says(v), "checker": v["checker"],
            "checker_version": str(v["checker_version"]), "context": v["context"].hex(),
            "context_about": {k: w[k] for k in ("language", "language version", "project", "declarations") if w.get(k)},
            "context_checked": False, "note": v.get("note"),
            "obligations": [{k: o.get(k) for k in ("n", "kind", "line", "result", "grade", "classes")} for o in d["obligations"]]}


def block(rows):
    """The words for a function from the rows of exactly its hash."""
    if not rows:
        return {"status": "not found", "validations": []}
    out = [row(v) for v in rows]
    settled = lambda r: sum(r["counts"].get(k, 0) for k in V.SETTLED)
    proved = sorted((r for r in out if r["result"] == "proved"), key=lambda r: GRADES.index(r["grade"]))
    partly = sorted((r for r in out if settled(r)), key=lambda r: GRADES.index(r["grade"]))
    if proved:
        status, best = "validated", proved[0]
    elif partly:
        status, best = "partly validated", partly[0]
    else:
        return {"status": "recorded", "validations": out}
    return {"status": status, "grade": best["grade"], "guessed": best["grade"] == "guessed", "validations": out}


def merge(sites, first_line, blk):
    """Put the index's word on the sites of a function, where a row can be matched site by site: the same number
    of sites, the same kinds in the same order, and every one on the same line of the function. A row without
    lines, or of code that is laid out otherwise, is not matched: the function's block still shows it.
    A site becomes `validated` only from an obligation that its row calls proved or moved."""
    kind = lambda k: "division" if k == "divisor" else k
    for r in sorted(blk.get("validations", ()), key=lambda r: GRADES.index(r["grade"]), reverse=True):
        obs = r["obligations"]
        r["sites_matched"] = len(obs) == len(sites) and all(
            kind(o["kind"]) == s["kind"] and o.get("line") is not None and o["line"] == s["line"] - first_line for o, s in zip(obs, sites))
        if not r["sites_matched"]:
            continue
        for o, s in zip(obs, sites):                  # the rows of a better grade come last and win
            if o["result"] in V.SETTLED:
                s["index"] = {"result": o["result"], "grade": o["grade"], "guessed": o["grade"] == "guessed",
                              "classes": o["classes"], "checker": r["checker"], "context": r["context"]}
                if o["result"] == "moved":
                    s["index"]["moved_to_caller"] = True
                if s["status"] != "proved (local)":
                    s["status"], s["grade"], s["guessed"] = "validated", o["grade"], o["grade"] == "guessed"
                    s["moved_to_caller"] = o["result"] == "moved"
