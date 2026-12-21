"""Check, on your own machine, what a validated-code index says about one function of one file.

    python3 -I index/verify.py INDEX FILE NAME [--repo URL] [--commit HASH] [--ref TAG] [--path PATH_IN_REPO]

INDEX is the static layout: a folder, or an http(s) URL of one. FILE is the source file, NAME the function
(`f`, or `Class.method`). Exit status: 0 accepted, 1 refused, 3 not in the index.

Standard library only, and nothing else of this repository is imported: this file is the whole client. It reads
your file as text. It never runs it.

What it does (5 GETs):

  1. ANCHOR.  It takes the bytes of the function's lines in your file (first decorator line to last line) and
     computes their SHA-256 itself. It asks the index for records with that anchor, and refuses a record whose
     own anchor field is another one.
  2. POINTER. It computes the git blob hash of your whole file itself, and refuses a record that points at a file
     with another blob hash, at other lines, or (if you say which repository, commit, tag or path you expect) at
     another place.
  3. HASH.    The record names a core-tree hash. The index's file table must list that same hash for this blob at
     the function's place in the file, and every validation row returned must carry exactly that hash, say that it
     is keyed on the core tree, and say under which grade of assumption (none, declared, guessed) each result
     holds. Anything else is refused.

What it CANNOT check, and what that means for trust:

  - It cannot compute the core-tree hash. That needs the lowering of this repository (pyport/loose.py) and the
    hash of shared/hashing.py. So the step from "these bytes" to "this checking tree" is the index's word. Steps
    1 and 2 make that word precise: it is about exactly your file's bytes and exactly these lines. Whoever has
    the tool can recompute the hash from the same bytes and compare; this file cannot.
  - It does not check any proof. A row says what a checker reported; the proofs are not in the index. Whoever
    can write the index can write "proved" (DESIGN.md section 7). There is no signature on the index.
  - It does not check that the pointer's repository really holds this blob at that commit. You can:
    `git rev-parse COMMIT:PATH` in a clone prints the blob hash that must equal the one shown here.
  - The whole file must match, not only the function. That is on purpose: the checking tree of a function also
    depends on the module around it (its constants, which names are rebound), so the same function text in
    another file may be another tree.
"""
import ast
import gzip
import hashlib
import json
import sys
import urllib.request

GRADES = ("none", "declared", "guessed")
DECLARED = {"declared", "stub", "name", "self", "closed", "library", "boundary", "stated"}   # all other classes: guessed
KEYED = "core-tree trees-1"


class Refused(Exception):
    """The index's answer does not match what was computed here. Nothing of it may be used."""


def fetch(index, name, counter):
    """One file of the layout, unzipped. A missing file is an error, never 'nothing stored'."""
    counter.append(name)
    if index.startswith(("http://", "https://")):
        with urllib.request.urlopen(index.rstrip("/") + "/" + name, timeout=20) as r:
            data = r.read()
    else:
        with open(index.rstrip("/") + "/" + name, "rb") as f:
            data = f.read()
    return gzip.decompress(data)


def shard(h, bits):
    """The name of the shard of a hash: its first `bits` bits, in hex."""
    return "%0*x" % ((bits + 3) // 4, int.from_bytes(h[:4], "big") >> (32 - bits))


def varint(b, i):
    n = s = 0
    while True:
        x = b[i]
        i += 1
        n |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return n, i


def ids_for(b, kind, h):
    """An exact shard: entries of (kind byte, 32-byte hash, count, ids as differences). kind 2 is the anchor."""
    i = 0
    while i < len(b):
        k, key = b[i], bytes(b[i + 1:i + 33])
        n, i = varint(b, i + 33)
        ids, last = [], 0
        for _ in range(n):
            d, i = varint(b, i)
            last += d
            ids.append(last)
        if (k, key) == (kind, h):
            return ids
    return []


def file_entry(b, blob):
    """A file shard: entries of (20-byte blob hash, places [(source, slot, path)], the functions' hashes)."""
    i = 0
    while i < len(b):
        key = bytes(b[i:i + 20])
        n, i = varint(b, i + 20)
        places = []
        for _ in range(n):
            source, i = varint(b, i)
            slot, i = varint(b, i)
            k, i = varint(b, i)
            places.append((source, slot, bytes(b[i:i + k]).decode()))
            i += k
        n, i = varint(b, i)
        hashes = [bytes(b[i + 32 * k:i + 32 * k + 32]) for k in range(n)]
        i += 32 * n
        if key == blob:
            return places, hashes
    return None


def function_lines(source, name):
    """(first line, last line) of the function `name` in a source text, decorators included. If the file defines
    the name more than once in one scope, the index calls the second one `name'`, the third `name''`."""
    found, repeat = [], len(name) - len(name.rstrip("'"))
    name = name.rstrip("'")

    def walk(node, prefix):
        for c in ast.iter_child_nodes(node):
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if prefix + c.name == name:
                    found.append((min([c.lineno] + [d.lineno for d in c.decorator_list]), c.end_lineno))
                walk(c, prefix + c.name + ".<locals>.")
            elif isinstance(c, ast.ClassDef):
                walk(c, prefix + c.name + ".")
            else:
                walk(c, prefix)
    walk(ast.parse(source), "")
    if repeat >= len(found):
        raise SystemExit(f"the file has {len(found)} functions named {name!r}")
    return found[repeat]


class Verifier:
    def __init__(self, index):
        self.index, self.gets = index, []

    def get(self, name):
        return fetch(self.index, name, self.gets)

    # ---- the three checks. Each raises Refused.
    def check_anchor(self, record, anchor):
        if record.get("anchor") != anchor.hex():
            raise Refused(f"anchor: the record of {record.get('qualname')} has anchor {str(record.get('anchor'))[:16]}.., "
                          f"the lines given here have {anchor.hex()[:16]}..")

    def check_pointer(self, record, source, blob, first, last, expect):
        if record.get("blob") != blob.hex():
            raise Refused(f"pointer: the record is about a file with git blob hash {record.get('blob')}, this file has "
                          f"{blob.hex()}. The same function text in another file may be another checking tree")
        if (record.get("line"), record.get("end_line")) != (first, last):
            raise Refused(f"pointer: the record is about lines {record.get('line')}-{record.get('end_line')}, not {first}-{last}")
        for key, want in expect.items():
            have = (source.get("prefix") or "") + record["path"] if key == "path" else source.get(key)
            if want is not None and have != want:
                raise Refused(f"pointer: the record's {key} is {have!r}, expected {want!r}")

    def check_hash(self, record, entry, slot_size, rows):
        places, hashes = entry
        slot, place = divmod(record["id"], slot_size)
        if slot not in [p[1] for p in places] or place >= len(hashes) or hashes[place].hex() != record.get("hash"):
            raise Refused("hash: the file table does not list the record's core-tree hash for this file at this place")
        for v in rows:
            d = v.get("detail") or {}
            if v.get("hash") != record["hash"]:
                raise Refused(f"hash: a validation for another hash ({str(v.get('hash'))[:16]}..) was returned")
            if d.get("keyed") != KEYED:
                raise Refused(f"hash: a validation that is not keyed on the core tree ({d.get('keyed')!r})")
            if d.get("grade") not in GRADES or "obligations" not in d:
                raise Refused("hash: a validation that does not say under which assumptions it holds")
            for o in d["obligations"]:
                grade = "none" if not o.get("classes") else "declared" if set(o["classes"]) <= DECLARED else "guessed"
                if o.get("result") in ("proved", "moved") and ("classes" not in o or o.get("grade") != grade):
                    raise Refused(f"hash: obligation {o.get('n')} is {o.get('result')} without the class of its assumptions")
                if o.get("result") in ("proved", "moved") and GRADES.index(grade) > GRADES.index(d["grade"]):
                    raise Refused("hash: a validation claims a better grade than one of its results has")

    # ---- the whole check
    def verify(self, source, name, expect=None):
        """source: the bytes of the file. Returns [(record, its source entry, validation rows)] of the records that
        passed every check. Raises Refused if a record for this anchor fails one, LookupError if there is none."""
        first, last = function_lines(source, name)
        anchor = hashlib.sha256(b"".join(source.splitlines(keepends=True)[first - 1:last])).digest()
        blob = hashlib.sha1(b"blob %d\0" % len(source) + source).digest()
        meta = json.loads(self.get("meta.json.gz"))
        ids = ids_for(self.get(f"exact/{shard(anchor, meta['exact_bits'])}.bin.gz"), 2, anchor)
        if not ids:
            raise LookupError(f"no record for anchor {anchor.hex()}: the index says nothing about these lines")
        out, refusals = [], []
        for fid in ids:
            block = json.loads(self.get(f"fn/{fid // meta['block']}.json.gz"))
            record = next((r for r in block if r.get("id") == fid), {"id": fid})
            try:
                self.check_anchor(record, anchor)
                src = meta["sources"][record["source"]]
                self.check_pointer(record, src, blob, first, last, expect or {})
                entry = file_entry(self.get(f"file/{shard(blob, meta['file_bits'])}.bin.gz"), blob)
                if entry is None:
                    raise Refused("hash: the file table has no entry for this file's blob hash")
                h = bytes.fromhex(record["hash"])
                rows = [v for v in self.rows(self.get(f"valid/{shard(h, meta['valid_bits'])}.json.gz"), record["hash"])]
                self.check_hash(record, entry, meta["slot"], rows)
                out.append((record, src, rows))
            except Refused as e:
                refusals.append(e)
        if not out:                       # the same lines may stand in several files; one that matches is enough
            raise refusals[0]
        return out

    def rows(self, data, h):
        return [v for v in json.loads(data) if v.get("hash") == h]


def report(record, src, rows):
    at = src.get("commit") or (f"{src.get('ref')} (a derived pointer: the tag of the installed version, not checked)"
                               if src.get("ref") else "no commit recorded")
    lines = [f"accepted: {record['qualname']}  {(src.get('prefix') or '') + record['path']}:{record['line']}-{record['end_line']}",
             f"  repository {src.get('repo') or 'not recorded'} @ {at}",
             f"  git blob {record['blob']}  anchor {record['anchor']}",
             f"  core-tree hash {record['hash']} (the index's word; this client cannot recompute it)"]
    if not rows:
        lines.append("  validations: none stored for this hash")
    for v in rows:
        d = v["detail"]
        counts = ", ".join(f"{n} {k}" for k, n in sorted(d.get("counts", {}).items()))
        lines.append(f"  validation: {v['result']} ({counts or 'no obligations'}) by {v['checker']} {str(v['checker_version'])[:24]}")
        lines.append(f"    assumptions: {d['grade']}" + (" -- GUESSED: at least one result rests on an assumption that nobody wrote"
                                                         if d["grade"] == "guessed" else ""))
        for o in d["obligations"]:
            if o["result"] in ("proved", "moved"):
                lines.append(f"    {o['kind']} #{o['n']}: {o['result']}, {o['grade']}" + (f" ({', '.join(o['classes'])})" if o["classes"] else ""))
        lines.append(f"    {v.get('note')}")
    lines.append("  not checked here: the core-tree hash itself, the proofs, and that the repository holds this blob")
    return "\n".join(lines)


def main(argv):
    flags = {"--repo": None, "--commit": None, "--ref": None, "--path": None}
    args = []
    while argv:
        a = argv.pop(0)
        if a in flags:
            flags[a] = argv.pop(0)
        else:
            args.append(a)
    if len(args) != 3:
        sys.exit(__doc__)
    index, path, name = args
    with open(path, "rb") as f:
        source = f.read()
    v = Verifier(index)
    try:
        got = v.verify(source, name, {k[2:]: x for k, x in flags.items()})
    except Refused as e:
        print(f"REFUSED ({len(v.gets)} GETs): {e}")
        return 1
    except LookupError as e:
        print(f"not in the index ({len(v.gets)} GETs): {e}")
        return 3
    for record, src, rows in got:
        print(report(record, src, rows))
    print(f"{len(v.gets)} GETs: {', '.join(v.gets)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
