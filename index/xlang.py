"""Lookup across languages: given a function in one language, find the same-meaning function in another.

    python3 -I index/run.py xlang corpus     # print the parallel corpus (xcorpus.py), run it in every language, lower it
    python3 -I index/run.py xlang measure    # retrieval per ordered pair of languages, near misses, the erasure ablation
    python3 -I index/run.py xlang borrow     # the obligations of matched pairs: how much of a proof could be offered
    python3 -I index/run.py xlang all        # the three, and scratch/xlang/results.json

Two things, never mixed (the rule of this folder, unchanged):

- **A validation is returned only for the exact full key**: the core-tree hash of the function as lowered AND its
  language and version. `validations` reads by both, `checked` refuses a row of another hash or another language.
  Two languages can lower to byte-identical trees (Python's and Kotlin's `index_of_max` do), so the hash alone is not enough
  once an index holds more than one language.
- **The neutral shape finds candidates, nothing else.** `normalise` erases what the adapters write differently for
  the same intent, `xshape` hashes what is left with the locals numbered, `xfeatures` are the fingerprint features of
  the erased tree. A candidate is always "similar, not validated", and says in which rules its language differs
  from the query's.

What is erased (`ERASURES`), why a pair that differs only there is worth offering, and why it is NOT the same
function:

  wrap      `Wrap(bits, signed, e)` is read as `e`. The fixed-width adapters put it around every `+ - *`; Python
            has none. Worth offering: on values that stay inside the width the two compute the same. Not the same:
            outside it one wraps (or, in C, is undefined) and the other goes on counting.
  fits      C's `Fits(bits, signed, e, kind)` is read as `e`, the entry statement that a declared array bound is
            positive is dropped, and C's guard `r == -1 ? -l : l / r` is read as `l / r`. The same reason as wrap;
            in C the difference is an obligation (undefined behaviour), not another value.
  typed     `Typed(e, claim)` is read as `e`: a declared type changes what may be assumed, not what is computed.
  aug       `x op= e` on a plain name is read as `x = x op e`. The Java, Kotlin, Go and C adapters lower it that
            way already. On a name the two are the same; on `a[i] op= e` they are not (the target is evaluated
            once), so that form is kept.
  neg       `-(1)` is read as the constant `-1`: Python's parser writes the first, the others the second.
  param     a leading `a = a0` where `a0` is a parameter that is read nowhere else is dropped and `a` named `a0`:
            Kotlin cannot assign a parameter, so its writers copy it first. The same function.
  compare   `a > b` is read as `b < a`, and `a >= b` as `b <= a` (one comparison, not a chain). Worth offering: the
            same truth value. Not the same: the operands are evaluated in the other order, so where both can fail
            another error comes first.
  loop      `for i in range(lo, hi): body` is read as `i = lo; while i < hi: body; i = i + 1`, unless the body
            has a `continue` of that loop. The Java and Go adapters lower `for (i = lo; i < n + 1; i++)` to the
            second form already, the Kotlin and Python adapters write the first. Worth offering: the same turns
            in the same order. Not the same: after the loop `i` is hi in one and hi - 1 (or unbound) in the other,
            the bound is evaluated every turn in one and once in the other, and the body may assign `i` in one.
  items     `for x in xs: body` over a plain name is read as `i = 0; while i < len(xs): body; i = i + 1` with
            `xs[i]` for `x`, where the body does not assign `x`, has no `continue` of that loop, and `x` is not
            read after it. C has no loop over the items, and writers of the other languages use both forms.
            Worth offering: the same items in the same order. Not the same: the forms part when the body changes
            the length of the list (and Go's `range` reads the slice once), and each `xs[i]` is an index
            obligation that the loop over the items does not have.
  length    C only: where the declaration says `xs[static n]` and `n` is never assigned, `n` is read as `len(xs)`
            and the parameter dropped. Worth offering: it is how C spells a list. Not the same: the declaration
            claims at least n items, a Python list has exactly len(xs).
  interface the function's name, the kinds of its parameters and the module's constants are left out, as in the
            adapters' cross-checks: a Java array may be null and a Python list may not.

What is NOT erased, on purpose, and a planted fault checks each:

  division  `floordiv` / `floormod` against `truncdiv` / `truncmod`. They differ on negative operands, so a shape
            that merged them would call `a // b` and `a / b` the same code. The fingerprint has an extra, separate
            kind of feature in which they are merged (`LOOSE`), so that the pair is still found: as a candidate
            whose line says that the division differs.
  index     `Item` is one node in every language but means "from the end if negative" in Python and "from the
            start only" elsewhere. Nothing to erase; every candidate of another language says so.
  constants, comparison operators, the order of statements: other code.
"""
import argparse
import collections
import dataclasses
import hashlib
import json
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True               # the adapters' folders are not ours to write to

from shared import hashing as H
from shared import tree as T

from . import coretree as C
from . import features as X
from . import query as Q
from . import store as S
from . import validate as V
from . import xcorpus as G

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "scratch" / "xlang"
FORMAT = "rattle-types/index/xshape-1"
ERASURES = ("wrap", "fits", "typed", "aug", "neg", "param", "length", "compare", "loop", "items")
LOOSE = 3                                    # the feature kind in which the two divisions are one (candidates only)
DIV = {"floordiv": "div?", "truncdiv": "div?", "floormod": "mod?", "truncmod": "mod?"}
SIMILAR = "similar, not validated"
TOOLS = "xlang-1"
RULES = ("ints", "index", "division", "bool_is_int")


# ---------------------------------------------------------------- the neutral shape

def _fields(x):
    return [f.name for f in dataclasses.fields(x) if f.name != "at"]


def _replace(x, go):
    return dataclasses.replace(x, **{f: go(getattr(x, f)) for f in _fields(x) if f != "claim"})


def _continues(stmts):
    """Is there a `continue` of this loop (not of a loop inside it)?"""
    for st in stmts:
        if isinstance(st, T.Continue):
            return True
        if isinstance(st, (T.For, T.While)):
            continue
        for f in _fields(st):
            v = getattr(st, f)
            if isinstance(v, tuple) and v and all(isinstance(y, T.Loose) for y in v) and _continues(v):
                return True
            if isinstance(st, T.Try) and f == "handlers" and any(_continues(h[2]) for h in v):
                return True
            if isinstance(st, T.Cases) and f == "arms" and any(_continues(arm[2]) for arm in v):
                return True
    return False


def _items(body, notes):
    """The `items` erasure over a whole (already normalised) body."""
    count = collections.Counter(n.id for n in T.walk(body) if isinstance(n, T.Name))

    def stored(stmts):
        out = set()
        for n in T.walk(stmts):
            if isinstance(n, (T.Comp, T.Later, T.Walrus, T.Delete, T.Try, T.With, T.Cases, T.UnknownStmt, T.Unknown)):
                return None
            for t in (n.targets if isinstance(n, T.Assign) else (n.target,) if isinstance(n, (T.For, T.Aug)) else ()):
                out |= {m.id for m in T.walk(t) if isinstance(m, T.Name)}
        return out

    def go(x):
        if isinstance(x, tuple):
            out = []
            for y in x:
                y = go(y)
                if isinstance(y, T.For) and isinstance(y.target, T.Name) and isinstance(y.seq, T.Name) and not y.orelse and not _continues(y.body):
                    name, st = y.target.id, stored(y.body)
                    inside = sum(1 for n in T.walk(y.body) if isinstance(n, T.Name) and n.id == name)
                    if st is not None and name not in st and y.seq.id not in st and count[name] == inside + 1:
                        i = T.Name("$item%d" % sum(notes[k] for k in notes if k == "items"), "local", at=y.at)
                        notes["items"] += 1

                        def sub(z, name=name, seq=y.seq, i=i):
                            if isinstance(z, T.Name) and z.id == name:
                                return T.Item(seq, i, at=z.at)
                            if isinstance(z, T.Loose):
                                return _replace(z, sub)
                            return tuple(sub(w) for w in z) if isinstance(z, tuple) else z
                        out.append(T.Assign((i,), T.Const(0, at=y.at), at=y.at))
                        y = T.While(T.Cmp(i, ("lt",), (T.Prim("len", (y.seq,), at=y.at),), at=y.at),
                                    (*sub(y.body), T.Assign((i,), T.Op("add", i, T.Const(1, at=y.at), at=y.at), at=y.at)), (), at=y.at)
                out.append(y)
            return tuple(out)
        if isinstance(x, (T.If, T.While, T.For)):
            return _replace(x, lambda v: go(v) if isinstance(v, tuple) and all(isinstance(w, T.Loose) for w in v) else v)
        return x
    return go(body)


def normalise(f, erase=ERASURES, merge_division=False):
    """(the function with the erasures applied, {erasure: how often it fired}). The result is for finding
    candidates only: it is not the function and nothing about it is a result. merge_division is the planted fault
    of the tests (and the loose fingerprint kind); the shape never uses it."""
    erase, notes = set(erase), collections.Counter()
    given = getattr(f, "given", ()) or ()
    lengths = {}
    if "length" in erase:
        for g in given:
            if len(g) == 4 and isinstance(g[1], T.Prim) and g[1].op == "len" and isinstance(g[2], T.Name):
                lengths.setdefault(g[2].id, g[1].args[0].id)
        assigned = {t.id for n in T.walk(f.body) if isinstance(n, T.Assign) for t in n.targets if isinstance(t, T.Name)} | \
                   {n.target.id for n in T.walk(f.body) if isinstance(n, T.Aug) and isinstance(n.target, T.Name)}
        lengths = {n: a for n, a in lengths.items() if n not in assigned}

    def go(x):
        name = type(x).__name__
        if name == "Wrap" and "wrap" in erase:
            notes["wrap %d" % x.bits] += 1
            return go(x.e)
        if name == "Fits" and "fits" in erase:
            notes["fits"] += 1
            return go(x.e)
        if name == "Typed" and "typed" in erase:
            notes["typed"] += 1
            return go(x.e)
        if isinstance(x, T.Name) and x.id in lengths:
            notes["length"] += 1
            return T.Prim("len", (T.Name(lengths[x.id], "local", at=x.at),), at=x.at)
        if "fits" in erase and isinstance(x, T.Choose) and isinstance(x.c, T.Cmp) and x.c.ops == ("eq",) and isinstance(x.c.rest[0], T.Const) \
                and x.c.rest[0].v == -1 and isinstance(x.b, T.Op) and x.b.op in ("truncdiv", "truncmod"):
            notes["fits"] += 1
            return go(x.b)
        if "aug" in erase and isinstance(x, T.Aug) and isinstance(x.target, T.Name):
            notes["aug"] += 1
            return T.Assign((go(x.target),), T.Op(x.op if not merge_division else DIV.get(x.op, x.op), go(x.target), go(x.e), at=x.at), at=x.at)
        if "neg" in erase and isinstance(x, T.Un) and x.op == "neg" and isinstance(x.e, T.Const) and type(x.e.v) is int:
            notes["neg"] += 1
            return T.Const(-x.e.v, at=x.at)
        if merge_division and isinstance(x, (T.Op, T.Aug)) and x.op in DIV:
            return dataclasses.replace(_replace(x, go), op=DIV[x.op])
        if "compare" in erase and isinstance(x, T.Cmp) and x.ops in (("gt",), ("ge",)):
            notes["compare"] += 1
            return T.Cmp(go(x.rest[0]), ("lt" if x.ops == ("gt",) else "le",), (go(x.first),), at=x.at)
        if isinstance(x, T.Loose):
            return _replace(x, go)
        if isinstance(x, tuple):
            out = []
            for y in x:
                if "fits" in erase and isinstance(y, T.Do) and type(y.e).__name__ == "Fits" and getattr(y.e, "kind", "") == "index":
                    continue
                y = go(y)
                if "loop" in erase and isinstance(y, T.For) and isinstance(y.target, T.Name) and isinstance(y.seq, T.Prim) and y.seq.op == "range" \
                        and len(y.seq.args) in (1, 2) and not y.orelse and not _continues(y.body):
                    notes["loop"] += 1
                    i = y.target
                    lo, hi = (T.Const(0, at=y.at), y.seq.args[0]) if len(y.seq.args) == 1 else y.seq.args
                    out.append(T.Assign((i,), lo, at=y.at))
                    y = T.While(T.Cmp(i, ("lt",), (hi,), at=y.at), (*y.body, T.Assign((i,), T.Op("add", i, T.Const(1, at=y.at), at=y.at), at=y.at)), (), at=y.at)
                out.append(y)
            return tuple(out)
        return x
    body = go(f.body)
    if "items" in erase:
        body = _items(body, notes)
    params = tuple((p[0], None, p[2]) for p in f.params if p[0] not in lengths)
    if "param" in erase:
        names = {p[0] for p in params}
        while body and isinstance(body[0], T.Assign) and len(body[0].targets) == 1 and isinstance(body[0].targets[0], T.Name) \
                and isinstance(body[0].e, T.Name) and body[0].e.id in names and body[0].targets[0].id not in names \
                and not any(isinstance(n, T.Name) and n.id == body[0].e.id for n in T.walk(body[1:])):
            new, old = body[0].e.id, body[0].targets[0].id
            notes["param"] += 1

            def ren(x, new=new, old=old):
                if isinstance(x, T.Name) and x.id == old and x.where in ("local", "shared"):
                    return dataclasses.replace(x, id=new)
                if isinstance(x, T.Loose):
                    return _replace(x, ren)
                return tuple(ren(y) for y in x) if isinstance(x, tuple) else x
            body = ren(body[1:])
    g = T.Function(f.name, params, body, f.generator, f.shared, {}, at=f.at)
    return g, dict(notes)


def xshape(g):
    """The hash of a normalised function: its locals numbered by first use, its name left out (hashing.shape)."""
    return hashlib.sha256(f"{FORMAT}\0{H.shape(g)}".encode()).digest()


def raw_shape(f):
    """The same over the tree as lowered, with only the interface left out (the adapters' `exact`)."""
    return xshape(T.Function(f.name, tuple((p[0], None, p[2]) for p in f.params), f.body, f.generator, f.shared, {}, at=f.at))


def xfeatures(g, loose=True):
    """{feature hash: region} of a normalised function: coretree.features, and with `loose` the features of the same
    tree with the two divisions named alike, as a kind of their own (so they can only meet each other)."""
    out = dict(C.features(g))
    if loose and any(isinstance(n, (T.Op, T.Aug)) and n.op in DIV for n in T.walk(g.body)):
        m, _ = normalise(g, erase=(), merge_division=True)
        for h, region in C.features(m).items():
            if h not in out:
                out.setdefault(hashlib.blake2b(bytes([LOOSE]) + h, digest_size=8).digest(), region)
    return out


def divisions(f):
    return sorted({n.op for n in T.walk(f.body) if isinstance(n, (T.Op, T.Aug)) and n.op in DIV})


WITNESSES = (
    ("truncating against floor division", lambda a, b: T.Op("floordiv", a, b), lambda a, b: T.Op("truncdiv", a, b)),
    ("truncating against floor remainder", lambda a, b: T.Op("floormod", a, b), lambda a, b: T.Op("truncmod", a, b)),
    ("< against <=", lambda a, b: T.Cmp(a, ("lt",), (b,)), lambda a, b: T.Cmp(a, ("le",), (b,))),
    ("a constant moved by one", lambda a, b: T.Op("add", a, T.Const(1)), lambda a, b: T.Op("add", a, T.Const(2))),
    ("the operands swapped", lambda a, b: T.Op("sub", a, b), lambda a, b: T.Op("sub", b, a)),
    ("an item against a plain name", lambda a, b: T.Item(a, b), lambda a, b: a),
)


def merged(shape, pairs=None):
    """The pairs of functions with different meanings that `shape` (function -> hash) gives one hash: the built-in
    witnesses, and `pairs` [(what, f, g)] of real trees. A shape used for lookup must return nothing here."""
    out = []
    for what, one, two in WITNESSES:
        fs = [T.Function("w", (("a", None, "plain"), ("b", None, "plain")), (T.Return(mk(T.Name("a", "local"), T.Name("b", "local"))),),
                         False, frozenset(), {}) for mk in (one, two)]
        if shape(fs[0]) == shape(fs[1]):
            out.append(what)
    for what, f, g in pairs or ():
        if shape(f) == shape(g):
            out.append(what)
    return out


def the_shape(f):
    return xshape(normalise(f)[0])


# ---------------------------------------------------------------- one function, described

def rules_of(lang):
    return {k: getattr(lang, k, None) for k in RULES}


def full_key(core, language, version):
    """The key of a validation: the tree's hash, the language and its version, the tools (validate.reuse_key)."""
    return V.reuse_key(core, language, version, TOOLS)


def describe(f, language, version, rules, name=None, erase=ERASURES, loose=True, raw=False):
    """What the index keeps of one lowered function. `hash` is the core-tree hash of the tree AS LOWERED: the
    erasures never touch it."""
    g, notes = normalise(f, erase)
    core = C.core_hash(f)
    return {"name": name or f.name, "language": language, "language_version": version, "rules": rules, "hash": core,
            "key": full_key(core, language, version), "xshape": xshape(g), "raw": raw_shape(f),
            "feats": dict(C.features(f)) if raw else xfeatures(g, loose), "nodes": C.nodes(g), "erased": notes,
            "divisions": divisions(f)}


def differs(q, r):
    """In which stated rules the candidate's language differs from the query's, and what was erased on either side:
    the reasons why a candidate is not the same function."""
    out = []
    if (q["language"], q["language_version"]) == (r["language"], r["language_version"]):
        return out
    for k, text in (("ints", "integers: %s here, %s there"), ("index", "a negative index: %s here, %s there"),
                    ("division", "the language's / and %%: %s here, %s there"), ("bool_is_int", "a bool is an int: %s here, %s there")):
        if q["rules"].get(k) != r["rules"].get(k):
            out.append(text % (q["rules"].get(k), r["rules"].get(k)))
    if q["divisions"] != r["divisions"]:
        out.append("DIVISION DIFFERS: %s here, %s there (not the same on negative operands)"
                   % (", ".join(q["divisions"]) or "none", ", ".join(r["divisions"]) or "none"))
    era = sorted(set(q["erased"]) | set(r["erased"]))
    if era:
        out.append("erased to compare: " + ", ".join(era))
    return out


# ---------------------------------------------------------------- the index, in memory

class Index:
    """Records of any languages, with the lookups that query.search needs. Ids are places in `recs`."""

    def __init__(self, recs, valids=()):
        self.recs = list(recs)
        self.df = collections.Counter(h for r in self.recs for h in r["feats"])
        self.post, self.byshape, self.byhash, self.bykey, self.v = {}, {}, {}, {}, {}
        for i, r in enumerate(self.recs):
            for k, h in enumerate(X.spread(r["feats"], lambda h: (X.bucket(self.df[h]), h)), 1):
                self.post.setdefault(h, {})[i] = k
            self.byshape.setdefault(r["xshape"], []).append(i)
            self.byhash.setdefault(r["hash"], []).append(i)
            self.bykey.setdefault(r["key"], []).append(i)
        self.bits = S.sketch_bits_for(len(self.post))
        self.sketch = S.make_sketch({h: (self.df[h], None) for h in self.post}, self.bits)
        for v in valids:
            self.v.setdefault(v["hash"], []).append(v)

    def header(self):
        return {"sketch_bits": self.bits, "functions": len(self.recs)}, self.sketch

    def feature(self, h):
        return (self.df[h], sorted(self.post[h].items())) if h in self.post else None

    def validations(self, h):
        return self.v.get(h, [])


def row(d, result="proved", note="a test row"):
    """A validation row for a description, in the form of validate.py, with the language in its context."""
    what = {"language": d["language"], "language version": d["language_version"], "tools": TOOLS}
    obs = [V.obligation(1, {"kind": "index", "result": result, "assumes": [], "proof": None})]
    return {"hash": d["hash"], "context": V.context_hash(what), "context_what": what, "checker": "xlang test rows",
            "checker_version": TOOLS, "result": V.verdict(obs), "proof": None, "proof_at": None, "note": note, "detail": V.detail(obs)}


def validations(index, d):
    """Rows for exactly this full key: this core-tree hash in this language and version. Never anything else."""
    return [v for v in index.validations(d["hash"])
            if (v["context_what"].get("language"), v["context_what"].get("language version")) == (d["language"], d["language_version"])]


def checked(d, rows):
    """The guard of every answer: a row must be about the hash that was asked for (validate.checked) and about the
    language that was asked for."""
    V.checked(d["hash"], rows)
    for v in rows:
        w = v.get("context_what") or {}
        if (w.get("language"), w.get("language version")) != (d["language"], d["language_version"]):
            raise AssertionError("a validation for %s %s was returned for a %s %s function (the same tree in another language is another claim)"
                                 % (w.get("language"), w.get("language version"), d["language"], d["language_version"]))
    return rows


def ask(index, d, top=5, lookup=validations, use_shape=True, hide=()):
    """{"validations": rows of exactly d's full key, "candidates": [..]}. A candidate is another function of the
    index, found by the neutral shape or by fingerprint, with `status`; only a record with d's own full key is
    "this exact code". No candidate carries a validation."""
    rows = checked(d, lookup(index, d))
    ranked, nread, probes = Q.search(index, d["feats"])
    scores = dict(ranked)
    shaped = [i for i in index.byshape.get(d["xshape"], ()) if i not in hide] if use_shape else []
    shaped.sort(key=lambda i: (index.recs[i]["key"] != d["key"], i))
    out = []
    for i in list(dict.fromkeys(shaped + [i for i, _ in ranked if i not in hide]))[:top]:
        r = index.recs[i]
        if r["key"] == d["key"]:
            status, why = "this exact code", []
        else:
            why = differs(d, r)
            how = "the same shape after erasing" if i in shaped else "by fingerprint, %d nodes (%+d)" % (r["nodes"], r["nodes"] - d["nodes"])
            if r["hash"] == d["hash"]:
                how = "the same checking tree in another language"
            status = f"{SIMILAR}: {how}"
        out.append({"id": i, "record": r, "score": scores.get(i, 1.0 if i in shaped else 0.0), "by": "shape" if i in shaped else "fingerprint",
                    "status": status, "differs": why, "its own validations": len(validations(index, r))})
    return {"hash": d["hash"], "validations": rows, "candidates": out, "read": nread, "features": len(d["feats"])}


def answer_checked(d, a):
    """The guard on a whole answer: validations only of d's key; every other record marked as similar."""
    checked(d, a["validations"])
    for cand in a["candidates"]:
        r = cand["record"]
        if r["key"] != d["key"] and not cand["status"].startswith(SIMILAR):
            raise AssertionError("a candidate of another key was not marked as similar: %r" % cand["status"])
        if "validations" in cand or "validation" in cand:
            raise AssertionError("a candidate carries a validation")
    return a


def render(d, a):
    lines = [f"query {d['name']} [{d['language']} {d['language_version']}]: {d['nodes']} nodes after erasing, core-tree hash {d['hash'].hex()[:16]}"]
    if not a["validations"]:
        lines.append("validation: none for this exact code in this language (what follows says nothing about validity)")
    for v in a["validations"]:
        lines.append(f"validation by {v['checker']}: {V.says(v)}")
    lines.append(f"candidates (read {a['read']} of {a['features']} features):")
    for k, cand in enumerate(a["candidates"], 1):
        r = cand["record"]
        lines.append(f"  {k}. {r['name']}  [{r['language']} {r['language_version']}]  score {cand['score']:.2f}  {cand['status']}")
        for w in cand["differs"]:
            lines.append(f"       {w}")
        if cand["its own validations"] and r["key"] != d["key"]:
            lines.append(f"       it has {cand['its own validations']} validation(s) of its own code: where to look, not a result about yours")
    return "\n".join(lines)


# ---------------------------------------------------------------- the adapters, as they are

class Tools:
    """The adapters' lowerings and runners, with everything they write sent to scratch/xlang."""

    def __init__(self, work=WORK):
        self.work = Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        self._langs = {}

    def jvm(self):
        from javaport import harness as JH, jvm_run, ktdump
        jvm_run.CLASSES = JH.CLASSES = self.work / "classes"
        ktdump.CLASSES, ktdump.HOME, JH.KHOME = self.work / "classes" / "kt", self.work / "kt" / "home", self.work / "kt" / "home"
        return JH, jvm_run, ktdump

    def go(self):
        from goport import godump
        godump.SCRATCH, godump.BIN = self.work / "go", self.work / "go" / "bin"
        return godump

    def language(self, lang, header=None):
        if lang not in self._langs:
            if lang == "python":
                from pyport import lang as pylang
                self._langs[lang] = pylang.PYTHON
            elif lang in ("java", "kotlin"):
                from javaport.rules import language
                self._langs[lang] = language(lang, {"java": "21", "kotlin": "2.5"}[lang])
            elif lang == "go":
                from goport.rules import language
                self._langs[lang] = language(header or self.go().dump_files([ROOT / "goport" / "samples" / "cross.go"])["header"])
            else:
                from cport.rules import language
                self._langs[lang] = language()
        return self._langs[lang]

    def lower(self, lang, path):
        """({short name: checking tree}, {short name: why not}) of one source file, by the language's adapter."""
        trees, refused = {}, {}
        if lang == "python":
            for q, _, f, unit in C.lower(X.parse(Path(path).read_bytes())):
                if f is None:
                    refused[q] = "the lowering raised"
                else:
                    trees[q] = f
        elif lang == "java":
            from javaport.jlower import functions
            _, jvm_run, _ = self.jvm()
            _, recs = jvm_run.dump_java([path])
            r = next(iter(recs))
            if not r.get("ok", True):
                raise RuntimeError(f"javac refuses {path}: {r.get('errors')}")
            for name, _, f, _ in functions(r["tree"]):
                trees[name.split(".")[-1]] = f
        elif lang == "kotlin":
            from javaport.klower import kotlin_functions
            _, _, ktdump = self.jvm()
            _, recs = ktdump.dump([path])
            for name, f, _ in kotlin_functions(recs[0]["tree"]):
                trees[name.split(".")[-1]] = f
        elif lang == "go":
            from goport.golower import functions
            dump = self.go().dump_files([path])
            if dump["errors"]:
                raise RuntimeError(f"Go refuses {path}: {dump['errors'][:3]}")
            self.language("go", dump["header"])
            for name, _, f, why in functions(dump):
                if f is None:
                    refused[name.split(".")[-1]] = why
                else:
                    trees[name.split(".")[-1]] = f
        elif lang == "c":
            from cport.cdump import Unit
            from cport.clower import functions
            for name, _, f, why in functions(Unit(Path(path), out=self.work / "c" / (Path(path).parent.name + "-" + Path(path).stem + ".json"))):
                if f is None:
                    refused[name] = why
                else:
                    trees[name] = f
        else:
            raise ValueError(lang)
        return trees, refused

    # ---- running the corpus
    def run_jvm(self, folder, algs):
        JH, jvm_run, _ = self.jvm()
        home, tag = jvm_run.jdk21(), folder.name
        jout, kout = self.work / "classes" / f"j-{tag}", self.work / "classes" / f"k-{tag}"
        jout.mkdir(parents=True, exist_ok=True)
        subprocess.run(["taskpolicy", "-b", f"{home}/bin/javac", f"-J-Djava.io.tmpdir={jvm_run.TMP}", "-J-XX:ActiveProcessorCount=2", "-nowarn",
                        "-d", str(jout), str(folder / G.FILES["java"])], check=True, env=jvm_run.env(home))
        JH.compile_kotlin(folder / G.FILES["kotlin"], kout)
        jvm = JH.JVM([jout, kout, JH.KLIB / "kotlin-stdlib.jar"])
        out = {"java": {}, "kotlin": {}}
        try:
            for a in algs:
                for lang, cls in (("java", "XJ"), ("kotlin", "XKKt")):
                    if lang in G.languages(a):
                        out[lang][a.key] = [jvm.call(cls, a.key, [list(x) if isinstance(x, list) else x for x in args]) for args in a.inputs]
        finally:
            jvm.close()
        return out

    def run_go(self, folder, algs):
        from goport.harness import driver, to_json
        godump = self.go()
        ty = {"int": "int", "ints": "[]int", "bool": "bool"}
        algs = [a for a in algs if "go" in G.languages(a)]
        sigs = {a.key: ([ty[t] for _, t in a.params], [ty[a.ret]]) for a in algs}
        work = self.work / "go" / folder.name
        work.mkdir(parents=True, exist_ok=True)
        (work / "x.go").write_text((folder / G.FILES["go"]).read_text())
        (work / "main.go").write_text(driver(sigs))
        binary = godump.build([work / "x.go", work / "main.go"], work / "bin" / "x")
        calls = [(a.key, args) for a in algs for args in a.inputs]
        lines = "".join(f"{k}\t{json.dumps([to_json(x, t) for x, t in zip(args, sigs[k][0])])}\n" for k, args in calls)
        p = subprocess.run([*godump.LOW, str(binary)], input=lines, capture_output=True, text=True, env=godump.env(), timeout=600)
        got = [json.loads(l) for l in p.stdout.splitlines()]
        if p.returncode != 0 or len(got) != len(calls):
            raise RuntimeError(f"the Go binary stopped after {len(got)} of {len(calls)} calls: {p.stderr[-800:]}")
        out = collections.defaultdict(list)
        for (k, _), g in zip(calls, got):
            out[k].append(("err", g["p"]) if g["p"] else ("ok", g["r"][0]))
        return dict(out)

    def run_c(self, folder, algs, setting, draw, per=12):
        """Compiled C under the sanitizers and plain -O2 (cport's harness). An empty list cannot be passed under
        `[static n]`, so those inputs are left out: {key: {input number: result}}."""
        import random
        from cport.harness import Case, build, run_binary
        algs = [a for a in algs if "c" in G.languages(a)]
        cases, which = [], []
        for a in algs:
            style = G.Style() if setting == "plain" else G.Style(random.Random(repr((7, setting, draw, "c", a.key))), G.VARIED)
            rt, params = G.C().signature(a, style)
            picks = [k for k, args in enumerate(a.inputs) if all(len(x) > 0 for x in args if isinstance(x, list))][:per]
            ins = []
            for k in picks:
                args, seen = [], False
                for x in a.inputs[k]:
                    if isinstance(x, list) and not seen:
                        args.append(len(x))
                        seen = True
                    args.append(list(x) if isinstance(x, list) else x)
                ins.append(tuple(args))
            case = Case(a.key, rt, params.replace("const ", ""), "", ins)     # the stub's own text; the function's keeps const
            case.source = lambda: ""
            cases.append(case)
            which.append(picks)
        text = (folder / G.FILES["c"]).read_text()
        cases[0].source = lambda: text
        work = self.work / "c" / f"run-{folder.name}"
        stubs = build(work, cases)
        san, _ = run_binary(work / "san", range(len(stubs)), timeout=600)
        plain, _ = run_binary(work / "plain", [k for k, v in san.items() if v[0] == "ok"], timeout=600)
        out, undefined = {a.key: {} for a in algs}, 0
        index = {a.key: n for n, a in enumerate(algs)}
        for k, (case, i) in enumerate(stubs):
            s = san[k]
            if s[0] != "ok":
                undefined += 1
                out[case.name][which[index[case.name]][i]] = ("err", "undefined: " + str(s[1:])[:80])
            elif plain.get(k) != s:
                out[case.name][which[index[case.name]][i]] = ("err", f"the sanitizer build says {s[1]}, -O2 says {plain.get(k)}")
            else:
                out[case.name][which[index[case.name]][i]] = ("ok", int(s[1].split(" ;")[0]))
        return out, undefined


# ---------------------------------------------------------------- the corpus: printed, run, lowered

SETTINGS = (("plain", 0), ("varied", 0), ("varied", 1))


def norm(r):
    return (r[0], int(r[1])) if r[0] == "ok" else ("err", "")


def corpus(tools, langs=G.LANGS, log=print, run=True):
    """Print every setting, run it in every language and compare with Python (or with Java, where Python cannot say
    the algorithm), lower it. Returns {"algs", "counts", "trees": {(setting, draw, lang): {key: tree}}, "events",
    "checked", "refused"}; cached by the texts of the sources and of the lowerings."""
    algs, counts = G.algorithms()
    texts, events = {}, {}
    for setting, draw in SETTINGS:
        for lang in langs:
            texts[setting, draw, lang], events[setting, draw, lang] = G.render(algs, lang, setting, draw)
    h = hashlib.sha256(repr(sorted(texts.items())).encode())
    for p in ("pyport/loose.py", "javaport/jlower.py", "javaport/klower.py", "goport/golower.py", "cport/clower.py", "shared/tree.py", "index/xlang.py"):
        if p != "index/xlang.py":
            h.update((ROOT / p).read_bytes())
    cache = tools.work / "cache" / f"corpus-{h.hexdigest()[:16]}-{'run' if run else 'norun'}.pickle"
    if cache.exists():
        with open(cache, "rb") as f:
            return pickle.load(f)
    out = {"algs": algs, "counts": counts, "trees": {}, "events": events, "checked": {}, "refused": {}, "langs": tuple(langs),
           "versions": {}, "rules": {}, "adapters": adapters()}
    for setting, draw in SETTINGS:
        folder = tools.work / "corpus" / f"{setting}{draw}"
        folder.mkdir(parents=True, exist_ok=True)
        for lang in langs:
            (folder / G.FILES[lang]).write_text(texts[setting, draw, lang])
        t0 = time.time()
        if run:
            out["checked"][setting, draw] = compare(tools, folder, algs, texts, setting, draw, langs, log)
        for lang in langs:
            trees, refused = tools.lower(lang, folder / G.FILES[lang])
            out["trees"][setting, draw, lang] = trees
            out["refused"][setting, draw, lang] = refused
            log(f"  {setting} {draw} {lang}: {len(trees)} lowered, {len(refused)} refused")
        log(f"  {setting} {draw}: {time.time() - t0:.0f} s")
    for lang in langs:
        L = tools.language(lang)
        out["versions"][lang], out["rules"][lang] = L.version, rules_of(L)
    cache.parent.mkdir(parents=True, exist_ok=True)
    with open(cache, "wb") as f:
        pickle.dump(out, f)
    return out


def adapters():
    """Which text of each adapter's lowering was imported: its git state, so the report can say."""
    out = {}
    for p in ("javaport/jlower.py", "javaport/klower.py", "goport/golower.py", "cport/clower.py", "pyport/loose.py", "shared/tree.py", "shared/check.py"):
        st = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", p], capture_output=True, text=True).stdout.strip()
        out[p] = (st[:2].strip() or "as committed") + " " + hashlib.sha256((ROOT / p).read_bytes()).hexdigest()[:12]
    return out


def compare(tools, folder, algs, texts, setting, draw, langs, log):
    """Run one setting in every language. The reference of an algorithm is Python's output of the PLAIN text (kept
    in the algorithm); where Python cannot say it, Java's. Returns the counts; raises on a disagreement."""
    got = {"python": G.run_python(texts[setting, draw, "python"], [a for a in algs if "python" in G.languages(a)])}
    if "java" in langs or "kotlin" in langs:
        got.update(tools.run_jvm(folder, algs))
    if "go" in langs:
        got["go"] = tools.run_go(folder, algs)
    stats, bad = collections.Counter(), []
    for a in algs:
        present = [l for l in ("python", "java", "kotlin", "go") if l in got and a.key in got[l]]
        ref = a.outputs if a.outputs is not None else got[present[0]][a.key]
        stats["functions"] += 1
        for l in present:
            stats[f"{l}: calls"] += len(ref)
            mine = [norm(r) for r in got[l][a.key]]
            if mine != [norm(r) for r in ref]:
                bad.append((a.key, l, a.family, [(i, x, y) for i, (x, y) in enumerate(zip(mine, map(norm, ref))) if x != y][:2]))
            if any(k != "ok" for k, _ in mine):
                bad.append((a.key, l, "raises", mine[:3]))
    if "c" in langs:
        cgot, undefined = tools.run_c(folder, algs, setting, draw)
        stats["c: calls with undefined behaviour"] = undefined
        for a in algs:
            if a.key not in cgot:
                continue
            ref = a.outputs if a.outputs is not None else got["java"][a.key]
            for i, r in cgot[a.key].items():
                stats["c: calls"] += 1
                if norm(r) != norm(ref[i]):
                    bad.append((a.key, "c", a.family, (i, r, ref[i])))
    for a in algs:                                   # a near miss must differ from its base in every language that runs it
        if a.near is None:
            continue
        for l in ("python", "java", "kotlin", "go"):
            if l in got and a.key in got[l] and a.near in got[l]:
                stats["near misses compared with their base"] += 1
                if [norm(r) for r in got[l][a.key]] == [norm(r) for r in got[l][a.near]]:
                    bad.append((a.key, l, "a near miss with the outputs of its base", a.mutation))
    log(f"  {setting} {draw}: " + "; ".join(f"{k} {v}" for k, v in sorted(stats.items())) + f"; disagreements {len(bad)}")
    if bad:
        raise RuntimeError(f"the generator's languages disagree ({len(bad)}): {bad[:5]}")
    return dict(stats)


def descriptions(data, setting, draw, lang, **kw):
    """{key: description} of one printed file."""
    memo = data.setdefault("memo", {})
    key = setting, draw, lang, repr(sorted(kw.items()))
    if key not in memo:
        memo[key] = {k: describe(f, lang, data["versions"][lang], data["rules"][lang], name=k, **kw)
                     for k, f in data["trees"][setting, draw, lang].items()}
    return memo[key]


# ---------------------------------------------------------------- measuring retrieval

def pct(n, d):
    return round(100.0 * n / d, 1) if d else None


def retrieve(index, where, q, target, read=None):
    """How one query fares: by shape, by fingerprint, and both as `ask` orders them. read: features read, in
    place of the query's adaptive 4 then 10."""
    shaped = index.byshape.get(q["xshape"], [])
    ranked = [i for i, _ in (Q.search(index, q["feats"], read, read) if read else Q.search(index, q["feats"]))[0]]
    both = list(dict.fromkeys(shaped + ranked))
    rank = lambda xs: xs.index(target) if target in xs else None
    return {"shape": "found" if shaped == [target] else "found, not alone" if target in shaped else "wrong" if shaped else "none",
            "fp": rank(ranked), "both": rank(both), "shaped": shaped}


def table(rows):
    """found first / top 5 / not found, in per cent, of a list of ranks (None: not ranked at all)."""
    n = len(rows)
    return {"n": n, "first": pct(sum(r == 0 for r in rows), n), "top5": pct(sum(r is not None and r < 5 for r in rows), n),
            "not found": pct(sum(r is None for r in rows), n)}


def measure_pair(data, src, dst, setting, kw=None, use=None):
    """Index `src`, query with `dst`. In the varied setting the same language is asked with its second draw."""
    kw = dict(kw or {})
    read = kw.pop("read", None)
    idx_d = descriptions(data, setting, 0, src, **kw)
    q_d = descriptions(data, setting, 1 if (src == dst and setting == "varied") else 0, dst, **kw)
    keys = sorted(idx_d)
    memo = data.setdefault("indexes", {})
    ikey = setting, src, repr(sorted(kw.items()))
    if ikey not in memo:
        memo[ikey] = Index([idx_d[k] for k in keys], valids=[row(idx_d[k]) for k in keys])
    index = memo[ikey]
    where = {k: i for i, k in enumerate(keys)}
    algs = {a.key: a for a in data["algs"]}
    ev_i, ev_q = data["events"][setting, 0, src], data["events"][setting, 1 if (src == dst and setting == "varied") else 0, dst]
    rows = []
    for k in sorted(q_d):
        if k not in where or (use and not use(algs[k])):
            continue
        r = retrieve(index, where, q_d[k], where[k], read)
        r.update(key=k, divides=G.divides(algs[k]), near=algs[k].near, family=algs[k].family,
                 same_structure=ev_i.get(k) == ev_q.get(k), same_hash=idx_d[k]["hash"] == q_d[k]["hash"], raw=idx_d[k]["raw"] == q_d[k]["raw"])
        rows.append(r)
    return rows, index, where, idx_d, q_d


def summary(rows):
    n = len(rows)
    out = {"n": n, "shape found": pct(sum(r["shape"].startswith("found") for r in rows), n),
           "shape found alone": pct(sum(r["shape"] == "found" for r in rows), n),
           "shape wrong": sum(r["shape"] == "wrong" for r in rows),
           "as lowered": pct(sum(r["raw"] for r in rows), n), "same core hash": sum(r["same_hash"] for r in rows)}
    for name in ("fp", "both"):
        t = table([r[name] for r in rows])
        out.update({f"{name} first": t["first"], f"{name} top5": t["top5"], f"{name} not found": t["not found"]})
    return out


def near_misses(data, src, dst, setting):
    """For every near miss pair (base A, mutant A') that both languages have: ask with dst's A and with dst's A' in
    an index of src that holds both, and in one that holds only the wrong one."""
    rows, index, where, idx_d, q_d = measure_pair(data, src, dst, setting)
    by = {r["key"]: r for r in rows}
    algs = {a.key: a for a in data["algs"]}
    out = collections.Counter()
    keys = sorted(idx_d)
    for a in data["algs"]:
        if a.near is None or a.key not in where or a.near not in where or a.key not in q_d or a.near not in q_d:
            continue
        for q, right, wrong in ((a.near, a.near, a.key), (a.key, a.key, a.near)):
            out["queries"] += 1
            ans = answer_checked(q_d[q], ask(index, q_d[q], top=5))
            order = [c["id"] for c in ans["candidates"]]
            r = by[q]
            pos = lambda xs, k: xs.index(where[k]) if where[k] in xs else 99
            ranked = [i for i, _ in Q.search(index, q_d[q]["feats"])[0]]
            out["the right one first (shape, then fingerprint)"] += order[:1] == [where[right]]
            out["the near miss first (shape, then fingerprint)"] += order[:1] == [where[wrong]]
            out["the right one first (fingerprint alone)"] += ranked[:1] == [where[right]]
            out["the near miss first (fingerprint alone)"] += ranked[:1] == [where[wrong]]
            out["the near miss ranked above the right one (fingerprint alone)"] += pos(ranked, wrong) < pos(ranked, right)
            out["the near miss has the query's shape"] += where[wrong] in r["shaped"]
            out["candidates"] += len(ans["candidates"])
            out["candidates marked 'similar, not validated'"] += sum(c["status"].startswith(SIMILAR) for c in ans["candidates"])
            out["validations returned"] += len(ans["validations"])
            out["candidates that have a row of their own"] += sum(c["its own validations"] > 0 for c in ans["candidates"])
    # only the wrong one is there: the base's record is hidden from the answer (the index has a row for every record)
    lone = collections.Counter()
    for a in data["algs"]:
        if a.near is None or a.key not in idx_d or a.near not in q_d:
            continue
        ans = answer_checked(q_d[a.near], ask(index, q_d[a.near], top=5, hide={where[a.near]} if a.near in where else ()))
        lone["queries"] += 1
        top = ans["candidates"][:1]
        first = bool(top) and top[0]["id"] == where[a.key]
        lone["the near miss first"] += first
        lone["the near miss offered by shape"] += any(c["by"] == "shape" and c["id"] == where[a.key] for c in ans["candidates"])
        lone["marked 'similar, not validated' when first"] += first and top[0]["status"].startswith(SIMILAR)
        lone["validations returned for the query"] += len(ans["validations"])
        lone["candidates that have a row of their own"] += sum(c["its own validations"] > 0 for c in ans["candidates"])
        if a.mutation.startswith("truncating"):
            lone["truncating against floor division: queries"] += 1
            lone["truncating against floor division: first, and its line says DIVISION DIFFERS"] += first and any("DIVISION DIFFERS" in w for w in top[0]["differs"])
    return dict(out), dict(lone)


def measure(data, log=print):
    langs = data["langs"]
    res = {"pairs": {}, "near": {}, "ablation": {}, "groups": {}}
    base = lambda a: a.near is None
    for setting in ("plain", "varied"):
        for src in langs:
            for dst in langs:
                if src == dst and setting == "plain":
                    continue
                rows, *_ = measure_pair(data, src, dst, setting)
                res["pairs"][f"{setting} {src}<-{dst}"] = summary(rows)
                res["groups"][f"{setting} {src}<-{dst}"] = {
                    "no division": summary([r for r in rows if not r["divides"]]),
                    "division": summary([r for r in rows if r["divides"]]),
                    "same structure": summary([r for r in rows if r["same_structure"]]),
                    "other structure": summary([r for r in rows if not r["same_structure"]]),
                    "base algorithms only": summary([r for r in rows if r["near"] is None])}
                if src != dst:
                    near, lone = near_misses(data, src, dst, setting)
                    res["near"][f"{setting} {src}<-{dst}"] = {"both in the index": near, "only the near miss in the index": lone}
                log(f"  {setting} {src}<-{dst}: {res['pairs'][f'{setting} {src}<-{dst}']}")
    # ablation, over all ordered pairs of different languages, varied setting
    variants = {"nothing erased": dict(erase=(), loose=False), "the adapters' erasures only (wrap, fits, typed, aug, neg, length)":
                dict(erase=("wrap", "fits", "typed", "aug", "neg", "length"), loose=False),
                "all erasures, no loose division kind": dict(loose=False), "all (the default)": {}, "all, reading up to 50 features": dict(read=50)}
    for e in ERASURES:
        if e not in ("fits", "typed", "length") or "c" in langs:
            variants[f"without {e}"] = dict(erase=tuple(x for x in ERASURES if x != e))
    for name, kw in variants.items():
        for setting in ("plain", "varied"):
            rows = []
            for src in langs:
                for dst in langs:
                    if src != dst:
                        rows += measure_pair(data, src, dst, setting, kw)[0]
            res["ablation"][f"{setting}: {name}"] = summary(rows)
            log(f"  ablation {setting}: {name}: {res['ablation'][f'{setting}: {name}']}")
    # the shape must not merge any near miss with its base, in any language or across them
    pairs, algs = [], {a.key: a for a in data["algs"]}
    for (setting, draw, lang), trees in data["trees"].items():
        for a in data["algs"]:
            if a.near and a.key in trees:
                for (s2, d2, l2), t2 in data["trees"].items():
                    if s2 == setting and a.near in t2:
                        pairs.append((f"{a.mutation}: {a.key} [{lang}] and {a.near} [{l2}] ({setting})", trees[a.key], t2[a.near]))
    res["shape"] = {"pairs of a near miss and its base compared": len(pairs), "given one shape": len(merged(the_shape, pairs)),
                    "given one shape if division is merged (the planted fault)": len(merged(lambda f: xshape(normalise(f, merge_division=True)[0]), pairs))}
    log(f"  shape: {res['shape']}")
    return res


# ---------------------------------------------------------------- borrowing: what the checker states in each language

def obligations(f, lang):
    """The sites of a function as the shared checker states them: [(kind, [goal text], status, [theorem names])],
    and the goals with the hypotheses that the helper's own proof used. Read-only use of shared/check.py and prove.py."""
    from shared import borrow as W
    from shared import check as K
    from shared import prove as P
    for k, n in enumerate(T.walk(f.body)):
        if len(tuple(n.at)) < 3:
            n.at = (*tuple(n.at)[:2], k)
    run = K.check(f, lang)
    if getattr(run, "too_large", False):
        return None
    planner = P.Planner(run)
    sites = []
    for key in sorted(run.sites, key=repr):
        site = run.sites[key]
        res = planner.plan(site)
        sites.append({"kind": site.kind, "goals": [W.goal_text(g.formulas)[1] for g in site.goals], "status": res.status,
                      "formulas": [P.Text().formula(fm) for g in site.goals for fm in g.formulas if fm[0] != "prop"],
                      "theorems": list(getattr(res, "theorems", ()) or ()), "site": site})
    return {"sites": sites, "made": dict(planner.made), "texts": dict(planner.texts)}


def borrow_pair(src, dst):
    """What the target's obligations share with the source's, for one matched pair (two `obligations` results)."""
    from shared import borrow as W
    out = collections.Counter()
    goals = collections.Counter(g for s in src["sites"] for g in s["goals"])
    proved = {g for s in src["sites"] if s["status"] in ("proved", "moved") for g in s["goals"]}
    bank = W.Bank()
    for name, (formulas, hyps) in src["made"].items():
        bank.add(list(formulas), list(hyps))
    theorems = set(src["texts"])
    single = {t for s in src["sites"] for t in s["formulas"]}
    out["source sites"] += len(src["sites"])
    for s in dst["sites"]:
        out["sites"] += 1
        out[f"sites {s['status']}"] += 1
        out["sites with a goal"] += bool(s["goals"])
        same = bool(s["goals"]) and all(g in goals for g in s["goals"])
        out["sites whose every goal is a goal of the source"] += same
        out["  and the source's site is settled (proved or moved)"] += same and all(g in proved for g in s["goals"])
        out["sites without a goal (stuck or no obligation)"] += not s["goals"]
        out["formulas"] += len(s["formulas"])
        out["formulas identical to a formula of the source, one by one"] += sum(t in single for t in s["formulas"])
        for g, goal in zip(s["goals"], s["site"].goals):
            out["goals"] += 1
            out["goals identical to a goal of the source"] += g in goals
            fit = bank.fit(goal)
            out["goals for which the source's proof fits (same goal, its hypotheses all present)"] += fit is not None
        if s["status"] in ("proved", "moved"):
            out["settled sites"] += 1
            out["settled sites whose theorems are all theorems of the source, text for text"] += bool(s["theorems"]) and all(t in theorems for t in s["theorems"])
        else:
            out["unsettled sites"] += 1
            out["unsettled sites for which a proof of the source fits every goal"] += bool(s["goals"]) and all(bank.fit(g) is not None for g in s["site"].goals)
    return out


def borrow(data, tools, log=print, langs=None):
    """Per ordered pair (source, target) of languages that the shared checker reads today, over the base algorithms
    of the plain and of the varied setting."""
    langs = [l for l in (langs or data["langs"]) if l != "c" or hasattr(T, "Fits")]     # C needs Fits and `given` in shared/tree.py
    res, obs = {"pairs": {}, "sites": {}, "failed": {}}, {}
    for setting in ("plain", "varied"):
        for lang in langs:
            L = tools.language(lang)
            got, failed = {}, collections.Counter()
            for a in data["algs"]:
                f = data["trees"][setting, 0, lang].get(a.key)
                if f is None or a.near is not None:
                    continue
                try:
                    o = obligations(f, L)
                except Exception as e:
                    failed[f"{type(e).__name__}: {str(e)[:60]}"] += 1
                    continue
                if o is None:
                    failed["too large for the checker"] += 1
                else:
                    got[a.key] = o
            obs[setting, lang] = got
            res["failed"][f"{setting} {lang}"] = dict(failed)
            st = collections.Counter(s["status"] for o in got.values() for s in o["sites"])
            kinds = collections.Counter(s["kind"] for o in got.values() for s in o["sites"])
            res["sites"][f"{setting} {lang}"] = {"functions": len(got), "sites": sum(st.values()), **{f"{k}": v for k, v in sorted(st.items())},
                                                 **{f"kind {k}": v for k, v in sorted(kinds.items())}}
            log(f"  {setting} {lang}: {res['sites'][f'{setting} {lang}']} {dict(failed)}")
        for src in langs:
            for dst in langs:
                if src == dst:
                    continue
                tot = collections.Counter()
                for k, o in obs[setting, dst].items():
                    if k in obs[setting, src]:
                        tot += borrow_pair(obs[setting, src][k], o)
                        tot["functions"] += 1
                tot = dict(tot)
                tot["share of formulas identical, one by one"] = pct(tot.get("formulas identical to a formula of the source, one by one", 0), tot.get("formulas", 0))
                tot["share of goals identical"] = pct(tot.get("goals identical to a goal of the source", 0), tot.get("goals", 0))
                tot["share of sites with a goal whose every goal is the source's"] = pct(tot.get("sites whose every goal is a goal of the source", 0), tot.get("sites with a goal", 0))
                tot["share of settled sites with the source's theorems, text for text"] = pct(tot.get("settled sites whose theorems are all theorems of the source, text for text", 0), tot.get("settled sites", 0))
                res["pairs"][f"{setting} {src}->{dst}"] = tot
                log("  %s %s->%s: goals identical %s %%, sites %s %%, theorems %s %%" % (
                    setting, src, dst, tot["share of goals identical"], tot["share of sites with a goal whose every goal is the source's"],
                    tot["share of settled sites with the source's theorems, text for text"]))
    return res


# ---------------------------------------------------------------- the command

def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -I index/run.py xlang")
    ap.add_argument("what", choices=("corpus", "measure", "borrow", "all", "query"))
    ap.add_argument("rest", nargs="*", help="query: KEY SOURCE_LANGUAGE TARGET_LANGUAGE [SETTING]")
    ap.add_argument("--langs", default=",".join(G.LANGS))
    ap.add_argument("--work", default=str(WORK))
    ap.add_argument("--no-run", action="store_true", help="lower only; do not compile and run the corpus")
    a = ap.parse_args(argv)
    tools = Tools(a.work)
    langs = tuple(a.langs.split(","))
    t0 = time.time()
    data = corpus(tools, langs, run=not a.no_run)
    print(f"corpus: {data['counts']}; languages {', '.join(data['langs'])}; {time.time() - t0:.0f} s")
    for k, v in sorted(data["checked"].items()):
        print(f"  run {k}: {v}")
    out = {"counts": data["counts"], "checked": {f"{s} {d}": v for (s, d), v in data["checked"].items()}, "adapters": data["adapters"],
           "lowered": {f"{s} {d} {l}": len(t) for (s, d, l), t in data["trees"].items()},
           "refused": {f"{s} {d} {l}": {k: str(w)[:200] for k, w in t.items()} for (s, d, l), t in data["refused"].items() if t},
           "versions": data["versions"]}
    if a.what == "query":
        key, src, dst = a.rest[:3]
        setting = a.rest[3] if len(a.rest) > 3 else "varied"
        idx_d = descriptions(data, setting, 0, dst)
        keys = sorted(idx_d)
        index = Index([idx_d[k] for k in keys], valids=[row(idx_d[k]) for k in keys])
        q = descriptions(data, setting, 0, src)[key]
        print(render(q, answer_checked(q, ask(index, q))))
        return 0
    if a.what in ("measure", "all"):
        out["measure"] = measure(data)
    if a.what in ("borrow", "all"):
        out["borrow"] = borrow(data, tools)
    name = Path(a.work) / ("results.json" if a.what == "all" else f"results-{a.what}.json")
    with open(name, "w") as f:
        json.dump(out, f, indent=1, default=str)
    print(f"written: {name}")
    return 0
