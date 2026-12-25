"""The checking tree of a Python function (pyport/loose.py), its core-tree hash (shared/hashing.py) and its features.

The identity of a function in the index is `core`: `shared.hashing.exact` over its checking tree, lowered from the
function and its module alone (no project, no stubs). It is the same on Python 3.12 to 3.15 and under every hash seed
(tested), which a hash over Python's own `ast` is not promised to be.

What the tree holds, and so what the hash covers:

- the qualified name, the parameters, the body as the checker reads it, whether it is a generator, the names that a
  nested function rebinds;
- the module-level constants that the body reads by name, and only those. `shared/check.py` reads a constant only
  through a `Name` of that id, so a constant that the function never names cannot change a result about it. The
  full table would make every function of a file change whenever any constant of the file does;
- NOT places (`at`), comments, layout or docstrings; and not what the lowering turns into `Unknown`: two sources
  that differ only inside a construct that the checker does not read have the same tree. The hash says "the same
  checking tree", which is what a checking result is about. It does not say "the same text": the anchor does that.

A function inside another function is lowered as its outer function sees it (its free names are those of the scopes
around it). It is not a unit of the checker: results are about the outer function. It is indexed to be found, and
its record says `unit: false`.

Nothing is imported or run; the code is parsed only. If the lowering fails, the function has no core hash and is
not indexed. There is no fallback to another hash.
"""
import ast
import dataclasses
import hashlib
import os

from pyport import loose
from shared import hashing as H
from shared import tree as T

from . import features as X

TREE_FORMAT = H.FORMAT                       # "trees-1": part of every hash
EXACT, NUMBERED, SHAPE = X.EXACT, X.NUMBERED, X.SHAPE
FEATURES = "rattle-types/index/core-tree-2"  # the format of the feature texts below
# Fields that the shape kind of a feature leaves out: names, constants and what only describes.
DROP = {"id", "v", "name", "fn", "shown", "why", "sig", "claim", "data", "names", "stores", "assumes"}
KEEP_TEXT = {"ops", "kinds"}                 # tuples of words that are structure, not names
MIN_NODES = 2                                # a feature is a subtree of at least this many tree nodes. A tree node is
                                             # coarser than an ast node (`a.b`: 2 tree nodes, 4 ast nodes); measured: 2
                                             # finds more than 3 (README)
_FIELDS = {}
_RULES = []


def rules():
    """The version of the rules that turn a source into a tree: the texts of the lowering and of the tree. The
    file layer (blob -> hashes) holds under one rules version only. As in pyport/index.py, the texts are the
    version, so nobody has to remember to raise a number."""
    if _RULES:
        return _RULES[0]
    here = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256(b"rattle-types/index/rules-1\0")
    for name in ("coretree.py", "../pyport/loose.py", "../pyport/lang.py", "../shared/tree.py", "../shared/hashing.py"):
        with open(os.path.join(here, name), "rb") as f:
            h.update(name.encode() + b"\0" + hashlib.sha256(f.read()).digest())
    _RULES.append(h.hexdigest()[:32])
    return _RULES[0]


def lower(tree, trim=True):
    """[(qualified name, def node, checking tree or None, is a unit)] for every function of a module, in source
    order and with the names of `features.functions` (a ' for each repeat). None: the lowering raised.
    trim=False keeps the module's whole table of constants in every tree (only to measure what trimming gives)."""
    mod = loose.Module(tree)
    out, seen = [], set()

    def go(n, prefix, outer):
        for c in ast.iter_child_nodes(n):
            if isinstance(c, ast.ClassDef):
                go(c, prefix + c.name + ".", outer)
            elif isinstance(c, X.DEFS):
                q = prefix + c.name
                while q in seen:
                    q += "'"
                seen.add(q)
                t = loose.Translate(mod)
                try:
                    f = t.function(c, q, outer if outer is not None else ())
                    used = {x.id for x in T.walk(f.body) if isinstance(x, T.Name)}
                    if trim:
                        f.constants = {k: v for k, v in f.constants.items() if k in used}
                    inner = frozenset(t.local | t.free)
                except RecursionError:
                    f, inner = None, frozenset(outer or ())
                out.append((q, c, f, outer is None))
                go(c, q + ".<locals>.", inner)
            else:
                go(c, prefix, outer)
    go(tree, "", None)
    return out


def core_hash(f):
    return bytes.fromhex(H.exact(f))


def shape_hash(f):
    """Local names numbered by first use, the function's own name and the constants left out: a pure rename keeps
    it (shared.hashing.shape)."""
    return bytes.fromhex(H.shape(f))


def nodes(f):
    return sum(1 for _ in T.walk(f))


def _fields(cls):
    got = _FIELDS.get(cls)
    if got is None:
        got = _FIELDS[cls] = [f.name for f in dataclasses.fields(cls) if f.name != "at"]
    return got


def _scan(x, out):
    """(tokens, shape text, nodes) of a tree. A token is a string, or ("$", name) for a local name. Every node
    of MIN_NODES or more is appended to `out`."""
    if isinstance(x, T.Loose):
        cls = type(x)
        name = cls.__name__
        local = cls is T.Name and x.where in ("local", "shared")
        toks, sh, n = [name + "("], [name + "("], 1
        for f in _fields(cls):
            v = getattr(x, f)
            if local and f == "id" or cls is T.Walrus and f == "name":
                toks += [("$", v), ","]
                sh.append("_,")
                continue
            t, s, k = _scan(v, out)
            toks += t
            toks.append(",")
            sh.append("_," if f in DROP else s + ",")
            n += k
        toks.append(")")
        sh.append(")")
        s = "".join(sh)
        if n >= MIN_NODES and out is not None:
            out.append((toks, s))
        return toks, s, n
    if isinstance(x, (tuple, list)):
        toks, sh, n = ["["], ["["], 0
        for y in x:
            t, s, k = _scan(y, out)
            toks += t
            toks.append(",")
            sh.append("_," if isinstance(y, str) else s + ",")
            n += k
        toks.append("]")
        sh.append("]")
        return toks, "".join(sh), n
    if isinstance(x, (frozenset, set)):
        s = "{" + ",".join(sorted(map(repr, x))) + "}"
    elif isinstance(x, dict):
        s = "{" + ",".join(f"{k!r}:{v!r}" for k, v in sorted(x.items(), key=lambda kv: repr(kv[0]))) + "}"
    else:
        s = f"{type(x).__name__}:{x!r}"
    return [s], s, 0


def _kept(x):
    """The shape text of a tuple of words that are structure (comparison operators, kinds)."""
    return "[" + "".join(f"str:{y!r}," for y in x) + "]"


def features(f):
    """{feature hash: region}: every subtree of MIN_NODES+ tree nodes of the body, in three kinds, as `features.features`
    does on Python's ast: exact; local names numbered by first use inside the subtree; shape (names and constants
    left out). The region is the index of the top-level statement. A kind is added only where its text differs from
    the kind before it."""
    out = {}
    for i, st in enumerate(f.body):
        subs = []
        _scan(st, subs)
        for toks, shape in subs:
            mp = {}
            exact = "".join(t if type(t) is str else repr(t[1]) for t in toks)
            numbered = "".join(t if type(t) is str else "$%d" % mp.setdefault(t[1], len(mp)) for t in toks)
            out.setdefault(X.fhash(EXACT, exact), i)
            if mp:
                out.setdefault(X.fhash(NUMBERED, numbered), i)
            if shape != exact:
                out.setdefault(X.fhash(SHAPE, shape), i)
    return out


def span(fn):
    """(first line, last line) of a def, its decorators included."""
    return min([fn.lineno] + [d.lineno for d in fn.decorator_list]), fn.end_lineno


def anchor(lines, first, last):
    """The anchor of a function: SHA-256 of the bytes of its lines as they stand in the file, line ends included
    (`sed -n 'FIRST,LASTp' FILE | shasum -a 256` gives the same). lines: bytes.splitlines(keepends=True)."""
    return hashlib.sha256(b"".join(lines[first - 1:last])).digest()


def blob_hash(data):
    """The git blob hash of a file's bytes (`git hash-object FILE`)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).digest()


def describe(source, feats=True):
    """One dict per function of a source file that has a tree: names, places, hashes, features. No source text.
    feats=False leaves the features out (hashes only: several times faster)."""
    return describe_tree(X.parse(source), source.splitlines(keepends=True), feats=feats)


def describe_tree(tree, lines, trim=True, feats=True):
    out, failed = [], []
    for q, fn, f, unit in lower(tree, trim):
        if f is None:
            failed.append(q)
            continue
        first, last = span(fn)
        out.append({"qualname": q, "line": first, "end_line": last, "unit": unit, "hash": core_hash(f),
                    "shape": shape_hash(f), "nodes": nodes(f), "anchor": anchor(lines, first, last),
                    "feats": features(f) if feats else None, "def": fn, "tree": f})
    return out, failed
