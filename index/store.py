"""File formats of the index, and readers for them. Every reader has the same five lookups:

    header()            the header and the rarity sketch (the hot file)
    feature(h)          (df, [(function id, rank)]) of a stored feature, or None
    function(i)         the record of one function
    exact(h), shape(h)  the function ids whose hash (the core-tree hash), or shape hash, is h
    validations(h)      the validations stored for exactly this hash

The sharded layout (`Static`) has three more: `anchor(a)` (ids by the SHA-256 of a function's source lines),
`file(blob)` (the function hashes of a file, by its git blob hash) and `meta()` (formats and sources).

Readers: Static (sharded files), SqlitePages (our own page reader, so a SQLite file can be read with HTTP Range
requests and every page counted) and SqliteLocal (Python's sqlite3, to check the page reader). Fetchers: Dir (local
files) and Http (GET, and Range for SQLite). Each fetcher counts requests and bytes.
"""
import gzip
import json
import struct
import urllib.request

FORMAT = "rattle-types/index/store-2"
EXACT_BITS = 12         # exact/shape hash shards
VALID_BITS = 8          # validation shards
FILE_BITS = 8           # file shards: git blob hash -> the function hashes of the file
SLOT = 4096             # function id = file slot * SLOT + place in the file
EXACT_KINDS = ((0, "hash"), (1, "shape"), (2, "anchor"))     # what the exact shards map to function ids
BLOCK = 8               # function records per file (measured: 32, 16, 8)
MAGIC = b"RTIX1\n"

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value) WITHOUT ROWID;
CREATE TABLE feature(hash BLOB PRIMARY KEY, id INTEGER, df INTEGER) WITHOUT ROWID;
CREATE TABLE hit(feature INTEGER, function INTEGER, rank INTEGER, PRIMARY KEY(feature, function)) WITHOUT ROWID;
CREATE TABLE function(id INTEGER PRIMARY KEY, path TEXT, qualname TEXT, line INTEGER, end_line INTEGER,
                      language TEXT, language_version TEXT, licence TEXT, hash BLOB, shape BLOB, nodes INTEGER,
                      anchor BLOB, blob BLOB, source INTEGER, unit INTEGER);
CREATE INDEX function_hash ON function(hash);
CREATE INDEX function_shape ON function(shape);
CREATE TABLE validation(hash BLOB, context BLOB, checker TEXT, checker_version TEXT, result TEXT, proof_hash TEXT,
                        proof_at TEXT, note TEXT, detail TEXT, PRIMARY KEY(hash, context, checker, checker_version)) WITHOUT ROWID;
CREATE TABLE context(hash BLOB PRIMARY KEY, what TEXT) WITHOUT ROWID;
"""
FN_FIELDS = ("path", "qualname", "line", "end_line", "language", "language_version", "licence", "hash", "shape", "nodes",
             "anchor", "blob", "source", "unit")
FN_BYTES = ("hash", "shape", "anchor", "blob")


# ---------------------------------------------------------------- encoding

def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def unvarint(b, i):
    n = s = 0
    while True:
        x = b[i]
        i += 1
        n |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return n, i


def prefix(h, bits):
    return int.from_bytes(h[:4], "big") >> (32 - bits)


def shard_name(p, bits):
    return "%0*x.bin.gz" % ((bits + 3) // 4, p)


def gz(data):
    return gzip.compress(data, 9, mtime=0)


def post_name(h, bits):
    return "post/" + shard_name(prefix(h, bits), bits)


def exact_name(h):
    return "exact/" + shard_name(prefix(h, EXACT_BITS), EXACT_BITS)


def file_name(blob):
    return "file/" + shard_name(prefix(blob, FILE_BITS), FILE_BITS)


def valid_name(h):
    return "valid/" + shard_name(prefix(h, VALID_BITS), VALID_BITS).replace(".bin", ".json")


def pack_file(blob, places, hashes):
    """One file: its git blob hash (20 bytes), where it stands [(source, slot, path)], and the core-tree hashes of
    its functions in source order. Files with equal bytes are one entry with several places."""
    out = bytearray(blob) + varint(len(places))
    for source, slot, path in places:
        p = path.encode()
        out += varint(source) + varint(slot) + varint(len(p)) + p
    out += varint(len(hashes)) + b"".join(hashes)
    return bytes(out)


def unpack_files(b):
    out, i = {}, 0
    while i < len(b):
        blob = bytes(b[i:i + 20])
        n, i = unvarint(b, i + 20)
        places = []
        for _ in range(n):
            source, i = unvarint(b, i)
            slot, i = unvarint(b, i)
            k, i = unvarint(b, i)
            places.append((source, slot, bytes(b[i:i + k]).decode()))
            i += k
        n, i = unvarint(b, i)
        out[blob] = {"places": places, "hashes": [bytes(b[i + 32 * k:i + 32 * k + 32]) for k in range(n)]}
        i += 32 * n
    return out


def pack_posting(h, df, hits):
    out = bytearray(h) + varint(df) + varint(len(hits))
    last = 0
    for fid, rank in hits:
        out += varint(fid - last) + bytes([rank])
        last = fid
    return bytes(out)


def unpack_postings(b):
    out, i = {}, 0
    while i < len(b):
        h = bytes(b[i:i + 8])
        df, i = unvarint(b, i + 8)
        n, i = unvarint(b, i)
        hits, last = [], 0
        for _ in range(n):
            d, i = unvarint(b, i)
            last += d
            hits.append((last, b[i]))
            i += 1
        out[h] = (df, hits)
    return out


def pack_exact(kind, h, ids):
    out = bytearray([kind]) + h + varint(len(ids))
    last = 0
    for fid in ids:
        out += varint(fid - last)
        last = fid
    return bytes(out)


def unpack_exact(b):
    out, i = {}, 0
    while i < len(b):
        kind, h = b[i], bytes(b[i + 1:i + 33])
        n, i = unvarint(b, i + 33)
        ids, last = [], 0
        for _ in range(n):
            d, i = unvarint(b, i)
            last += d
            ids.append(last)
        out[kind, h] = ids
    return out


def public(r, fid):
    return {"id": fid, **{k: (r[k].hex() if isinstance(r[k], bytes) else r[k]) for k in FN_FIELDS}}


def public_valid(v, contexts):
    return {**{k: (x.hex() if isinstance(x, bytes) else x) for k, x in v.items()},
            "context_what": contexts.get(v["context"])}


def pack_hot(head, sketch):
    h = json.dumps(head, sort_keys=True, separators=(",", ":")).encode()
    return MAGIC + struct.pack(">I", len(h)) + h + sketch


def unpack_hot(b):
    assert b[:6] == MAGIC, "not a hot file"
    n = struct.unpack(">I", b[6:10])[0]
    return json.loads(b[10:10 + n]), bytes(b[10 + n:])


# ---------------------------------------------------------------- the rarity sketch
# Every query must know which of its features are stored and how rare they are, before it reads any posting.
# That is the most used data of all, so it sits in the hot file: one 4-bit df bucket per cell (0 = nothing stored),
# the largest bucket where two features share a cell. A wrong cell can only cost a read or skip a feature; the
# posting itself, read after, has the true df.

def sketch_bits_for(n):
    bits = 10
    while (1 << bits) < 2 * n:
        bits += 1
    return bits


def cell(h, bits):
    return int.from_bytes(h[-4:], "big") & ((1 << bits) - 1)


def make_sketch(post, bits):
    from .features import bucket
    s = bytearray(1 << (bits - 1))
    for h, (df, _) in post.items():
        c = cell(h, bits)
        b = bucket(df)
        old = (s[c >> 1] >> (4 * (c & 1))) & 15
        if b > old:
            s[c >> 1] = (s[c >> 1] & ~(15 << (4 * (c & 1))) & 255) | (b << (4 * (c & 1)))
    return bytes(s)


def sketch_get(s, h, bits):
    c = cell(h, bits)
    return (s[c >> 1] >> (4 * (c & 1))) & 15


# ---------------------------------------------------------------- fetchers

class Counted:
    def __init__(self):
        self.requests = 0
        self.bytes = 0
        self.by = {}

    def reset(self):
        self.requests = self.bytes = 0
        self.by = {}

    def count(self, name, n):
        self.requests += 1
        self.bytes += n
        k = name.split("/")[0]
        self.by[k] = self.by.get(k, 0) + n


class Dir(Counted):
    """Local files; counts what a static server would send (the stored, compressed bytes)."""

    def __init__(self, root):
        super().__init__()
        self.root = root.rstrip("/")

    def get(self, name):
        with open(f"{self.root}/{name}", "rb") as f:
            b = f.read()
        self.count(name, len(b))
        return b

    def range(self, name, start, n):
        with open(f"{self.root}/{name}", "rb") as f:
            f.seek(start)
            b = f.read(n)
        self.count(name, len(b))
        return b


class Http(Counted):
    """HTTP GET and Range from a static server. Counts body bytes as received on the wire, and requests."""

    def __init__(self, base):
        super().__init__()
        self.base = base.rstrip("/")
        assert self.base.startswith(("http://127.0.0.1", "http://localhost")), "local servers only"

    def _open(self, req):
        with urllib.request.urlopen(req, timeout=10) as r:
            b = r.read()
            return r.status, b

    def get(self, name):
        status, b = self._open(urllib.request.Request(f"{self.base}/{name}"))
        self.count(name, len(b))
        return b

    def range(self, name, start, n):
        req = urllib.request.Request(f"{self.base}/{name}", headers={"Range": f"bytes={start}-{start + n - 1}"})
        status, b = self._open(req)
        assert status == 206 and len(b) <= n, "the server must answer Range requests"
        self.count(name, len(b))
        return b


# ---------------------------------------------------------------- the sharded layout

class Static:
    def __init__(self, fetch, cache=True):
        self.f, self.cache, self.files = fetch, cache, {}
        self._head = None

    def fork(self):
        """A new reader that starts with this one's cache (to measure a client that has only the hot file)."""
        r = Static(self.f, self.cache)
        r.files, r._head = dict(self.files), self._head
        return r

    def _file(self, name):
        if name not in self.files:
            b = gzip.decompress(self.f.get(name))
            if not self.cache:
                return b
            self.files[name] = b
        return self.files[name]

    def header(self):
        if self._head is None:
            self._head = unpack_hot(self._file("hot.bin.gz"))
        return self._head

    def feature(self, h):
        bits = self.header()[0]["post_bits"]
        name = "post/" + shard_name(prefix(h, bits), bits)
        key = ("post", name)
        if key not in self.files:
            self.files[key] = unpack_postings(self._file(name))
        return self.files[key].get(h)

    def function(self, fid):
        block = (self._head[0] if self._head else self.meta())["block"]      # no hot file needed for a record
        rows = json.loads(self._file("fn/%d.json.gz" % (fid // block)))
        r = next(r for r in rows if r["id"] == fid)
        return {**r, **{k: bytes.fromhex(r[k]) for k in FN_BYTES}}

    def anchor(self, h):
        return self._exact(2, h)

    def file(self, blob):
        """What is stored for a file with this git blob hash: {"places": [(source, slot, path)], "hashes": [..]},
        or None. One GET. The hashes hold under the rules version of `meta()` only."""
        name = file_name(blob)
        key = ("file", name)
        if key not in self.files:
            self.files[key] = unpack_files(self._file(name))
        return self.files[key].get(blob)

    def meta(self):
        return json.loads(self._file("meta.json.gz"))

    def _exact(self, kind, h):
        name = exact_name(h)
        key = ("exact", name)
        if key not in self.files:
            self.files[key] = unpack_exact(self._file(name))
        return self.files[key].get((kind, h), [])

    def exact(self, h):
        return self._exact(0, h)

    def shape(self, h):
        return self._exact(1, h)

    def validations(self, h):
        rows = json.loads(self._file(valid_name(h)))
        return [{**r, "hash": bytes.fromhex(r["hash"]), "context": bytes.fromhex(r["context"])}
                for r in rows if bytes.fromhex(r["hash"]) == h]


# ---------------------------------------------------------------- SQLite through our own page reader

def sq_varint(b, i):
    n = 0
    for k in range(8):
        x = b[i + k]
        n = (n << 7) | (x & 0x7F)
        if x < 0x80:
            return n, i + k + 1
    return (n << 8) | b[i + 8], i + 9


def sq_record(b):
    hs, i = sq_varint(b, 0)
    types = []
    while i < hs:
        t, i = sq_varint(b, i)
        types.append(t)
    out, j = [], hs
    for t in types:
        if t == 0:
            out.append(None)
        elif t <= 6:
            n = (1, 2, 3, 4, 6, 8)[t - 1]
            out.append(int.from_bytes(b[j:j + n], "big", signed=True))
            j += n
        elif t == 7:
            out.append(struct.unpack(">d", b[j:j + 8])[0])
            j += 8
        elif t in (8, 9):
            out.append(t - 8)
        else:
            n = (t - 12) // 2
            v = bytes(b[j:j + n])
            out.append(v if t % 2 == 0 else v.decode("utf-8"))
            j += n
    return out


class SqlitePages:
    """Reads a SQLite file page by page through a fetcher's range(), with a page cache. Only what the lookups need:
    table b-trees by rowid, index b-trees (and WITHOUT ROWID tables) by a key prefix, overflow pages."""

    def __init__(self, fetch, name="index.sqlite", readahead=True, _from=None):
        self.f, self.name, self.readahead = fetch, name, readahead
        if _from:
            self.pages, self.ps, self.usable, self.roots, self._head = dict(_from.pages), _from.ps, _from.usable, _from.roots, _from._head
            return
        self.pages = {}
        h = self.f.range(name, 0, 100)
        assert h[:16] == b"SQLite format 3\x00"
        ps = int.from_bytes(h[16:18], "big")
        self.ps = 65536 if ps == 1 else ps
        self.usable = self.ps - h[20]
        self.roots = {r[1]: r[3] for r in self._table(1)}
        self._head = None

    def fork(self):
        return SqlitePages(self.f, self.name, self.readahead, _from=self)

    def prefetch(self, first, n):
        """Read n pages from `first` in one Range request (an overflow chain written by VACUUM is contiguous)."""
        miss = [p for p in range(first, first + n) if p not in self.pages]
        if len(miss) > 1:
            a, b = miss[0], miss[-1]
            data = self.f.range(self.name, (a - 1) * self.ps, (b - a + 1) * self.ps)
            for k in range(len(data) // self.ps):
                self.pages.setdefault(a + k, data[k * self.ps:(k + 1) * self.ps])

    def page(self, n):
        if n not in self.pages:
            self.pages[n] = self.f.range(self.name, (n - 1) * self.ps, self.ps)
        return self.pages[n]

    def _cells(self, n):
        d = self.page(n)
        o = 100 if n == 1 else 0
        t = d[o]
        k = int.from_bytes(d[o + 3:o + 5], "big")
        hl = 12 if t in (2, 5) else 8
        right = int.from_bytes(d[o + 8:o + 12], "big") if t in (2, 5) else None
        return t, [int.from_bytes(d[o + hl + 2 * i:o + hl + 2 * i + 2], "big") for i in range(k)], right, d

    def _payload(self, d, i, size, table):
        u = self.usable
        x = u - 35 if table else (u - 12) * 64 // 255 - 23
        if size <= x:
            return d[i:i + size]
        m = (u - 12) * 32 // 255 - 23
        k = m + (size - m) % (u - 4)
        local = k if k <= x else m
        out = bytearray(d[i:i + local])
        nxt = int.from_bytes(d[i + local:i + local + 4], "big")
        if self.readahead:
            self.prefetch(nxt, -(-(size - len(out)) // (u - 4)))
        while len(out) < size:
            p = self.page(nxt)
            nxt = int.from_bytes(p[:4], "big")
            out += p[4:4 + min(u - 4, size - len(out))]
        return bytes(out)

    def _table(self, root):
        """All rows of a table b-tree (used for the schema only)."""
        t, ptrs, right, d = self._cells(root)
        if t == 13:
            out = []
            for p in ptrs:
                size, i = sq_varint(d, p)
                _, i = sq_varint(d, i)
                out.append(sq_record(self._payload(d, i, size, True)))
            return out
        kids = [int.from_bytes(d[p:p + 4], "big") for p in ptrs] + [right]
        return [r for c in kids for r in self._table(c)]

    def row(self, table, rowid):
        n = self.roots[table]
        while True:
            t, ptrs, right, d = self._cells(n)
            if t == 13:
                for p in ptrs:
                    size, i = sq_varint(d, p)
                    rid, i = sq_varint(d, i)
                    if rid == rowid:
                        r = sq_record(self._payload(d, i, size, True))
                        r[0] = rid if r[0] is None else r[0]
                        return r
                return None
            n = right
            for p in ptrs:
                if rowid <= sq_varint(d, p + 4)[0]:
                    n = int.from_bytes(d[p:p + 4], "big")
                    break

    def scan(self, name, key):
        """The records of an index b-tree whose first fields equal `key`, in order."""
        out = []
        self._scan(self.roots[name], tuple(key), out)
        return out

    def _scan(self, n, key, out):
        t, ptrs, right, d = self._cells(n)
        k = len(key)
        for p in ptrs:
            if t == 10:
                size, i = sq_varint(d, p)
                r = sq_record(self._payload(d, i, size, False))
                pre = tuple(r[:k])
                if pre == key:
                    out.append(r)
                elif pre > key:
                    return True
            else:
                size, i = sq_varint(d, p + 4)
                r = sq_record(self._payload(d, i, size, False))
                pre = tuple(r[:k])
                if pre >= key:
                    if self._scan(int.from_bytes(d[p:p + 4], "big"), key, out):
                        return True
                    if pre != key:
                        return True
                    out.append(r)
        return self._scan(right, key, out) if t == 2 else False

    # the five lookups
    def header(self):
        if self._head is None:
            head = json.loads(self.scan("meta", ("header",))[0][1])
            self._head = head, self.scan("meta", ("sketch",))[0][1]
        return self._head

    def feature(self, h):
        f = self.scan("feature", (h,))
        if not f:
            return None
        return f[0][2], [(r[1], r[2]) for r in self.scan("hit", (f[0][1],))]

    def function(self, fid):
        r = self.row("function", fid)
        return dict(zip(("id",) + FN_FIELDS, r))

    def exact(self, h):
        return [r[-1] for r in self.scan("function_hash", (h,))]

    def shape(self, h):
        return [r[-1] for r in self.scan("function_shape", (h,))]

    def validations(self, h):
        cols = ("hash", "context", "checker", "checker_version", "result", "proof_hash", "proof_at", "note", "detail")
        out = []
        for r in self.scan("validation", (h,)):
            v = dict(zip(cols, r))
            v["detail"] = json.loads(v["detail"])
            what = self.scan("context", (v["context"],))
            v["context_what"] = json.loads(what[0][1]) if what else None
            out.append(v)
        return out


class SqliteLocal:
    """The same lookups through Python's sqlite3: the reference for SqlitePages."""

    def __init__(self, path):
        import sqlite3
        self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        self._head = None

    def header(self):
        if self._head is None:
            q = lambda k: self.db.execute("SELECT value FROM meta WHERE key=?", (k,)).fetchone()[0]
            self._head = json.loads(q("header")), q("sketch")
        return self._head

    def feature(self, h):
        f = self.db.execute("SELECT id, df FROM feature WHERE hash=?", (h,)).fetchone()
        if not f:
            return None
        return f[1], list(self.db.execute("SELECT function, rank FROM hit WHERE feature=? ORDER BY function", (f[0],)))

    def function(self, fid):
        r = self.db.execute("SELECT id, %s FROM function WHERE id=?" % ",".join(FN_FIELDS), (fid,)).fetchone()
        return dict(zip(("id",) + FN_FIELDS, r))

    def exact(self, h):
        return [r[0] for r in self.db.execute("SELECT id FROM function WHERE hash=? ORDER BY id", (h,))]

    def shape(self, h):
        return [r[0] for r in self.db.execute("SELECT id FROM function WHERE shape=? ORDER BY id", (h,))]

    def validations(self, h):
        cols = ("hash", "context", "checker", "checker_version", "result", "proof_hash", "proof_at", "note", "detail")
        out = []
        for r in self.db.execute("SELECT %s FROM validation WHERE hash=? ORDER BY context, checker, checker_version"
                                 % ",".join(cols), (h,)):
            v = dict(zip(cols, r))
            v["detail"] = json.loads(v["detail"])
            w = self.db.execute("SELECT what FROM context WHERE hash=?", (v["context"],)).fetchone()
            v["context_what"] = json.loads(w[0]) if w else None
            out.append(v)
        return out
