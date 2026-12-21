"""The file layer: the git blob hash of a file -> the core-tree hashes of its functions.

Two uses:

- **Is this whole file known?** `known(store, source)`: one GET. If the blob hash is stored, every function of the
  file is in the index, and their hashes come back without lowering anything. The stored hashes hold under one
  rules version (coretree.rules); with other rules the answer is "rehash".
- **What changed between two versions of a file?** `compare(old_hashes, new_source)`: a function of the new
  version whose core-tree hash is among the old version's hashes needs no recheck of its own tree. (Its results
  may still rest on callees that changed: that is the context of a validation, not this layer.)

The rule: **only a hash says "unchanged".** Every function of the new version is lowered and hashed. A text diff
(`hint`) may order that work or predict it, and `hint_quality` measures how good the prediction is, but a function
is never called unchanged because the diff did not touch its lines: a changed module-level constant, a name that
became rebound, or a new `global` elsewhere in the file changes a function's tree without touching its lines.
`checked` enforces this: it rehashes every function that an answer calls unchanged.
"""
import difflib

from . import coretree as C


def known(store, source):
    """(entry, why): the stored entry of a file with these bytes, {"places", "hashes"}, or None. One GET, plus the
    small meta file once. None with why = "rules" if the index was built under other lowering rules."""
    if store.meta().get("rules") != C.rules():
        return None, "rules"
    e = store.file(C.blob_hash(source))
    return e, ("known" if e else "unknown")


def hashes(source):
    """[(qualified name, core-tree hash, first line, last line)] of the functions of a source text."""
    return [(d["qualname"], d["hash"], d["line"], d["end_line"]) for d in C.describe(source, feats=False)[0]]


def compare(old_hashes, new_source):
    """[(qualified name, hash, unchanged)] for every function of the new version. unchanged: its hash is one of
    the old version's. Every function is hashed; nothing else is evidence."""
    old = set(old_hashes)
    return [(q, h, h in old) for q, h, _, _ in hashes(new_source)]


def hint(old_source, new_source, spans=None):
    """The names of the new version's functions whose lines a text diff touches. A HINT: which functions to hash
    first, or how many will probably change. Never an answer. spans: [(name, hash, first line, last line)] of the
    new version, if the caller has them already."""
    a, b = old_source.splitlines(), new_source.splitlines()
    touched = set()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            touched.update(range(j1 + 1, max(j2, j1 + 1) + 1))       # a pure deletion touches the line after it
    spans = hashes(new_source) if spans is None else spans
    return {q for q, _, first, last in spans if any(first <= n <= last for n in touched)}


def checked(old_hashes, new_source, rows):
    """The guard: an answer may call a function unchanged only if its hash, computed here from the new source, is
    the hash that the answer gives and is one of the old version's hashes."""
    now = {q: h for q, h, _, _ in hashes(new_source)}
    old = set(old_hashes)
    for q, h, unchanged in rows:
        if unchanged and (now.get(q) != h or h not in old):
            raise AssertionError(f"{q} was called unchanged, but its core-tree hash is not one of the old version's")
    return rows


def hint_quality(old_source, new_source):
    """How the diff hint would have done against the hashes: (functions, changed by hash, changed but not touched
    by the diff, touched by the diff but unchanged)."""
    old = {h for _, h, _, _ in hashes(old_source)}
    rows = compare(old, new_source)
    touched = hint(old_source, new_source)
    changed = {q for q, _, same in rows if not same}
    return len(rows), len(changed), len(changed - touched), len(touched - changed)
