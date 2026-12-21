"""Hashes of checking trees, for finding equal code again. DESIGN.md section 11.1.

  exact     every field of every node but its place; names as written. Two trees with the same exact hash are the
            same code
  shape     the same, but local names are numbered by first use, so `a - b` and `b - a` differ while a pure rename of
            locals gives the same hash. Names of other scopes (module-level, builtins, attributes) stay as written,
            since they mean other things in other places
  subtrees  the exact hash of every statement and expression, so that equal subtrees can be stored once (`Store`)

A hash says that two pieces of code are the same, never that a proof of one holds for the other. A result may be
reused only under the same key: the code's hash together with everything that the result rests on, such as the
interfaces of the callees, the module-level constants and the receiver's facts (`reuse_key`).
"""
import hashlib
from dataclasses import fields
from . import tree as T

FORMAT = "trees-1"


def _h(text):
    return hashlib.sha256(f"{FORMAT}\0{text}".encode("utf-8", "surrogatepass")).hexdigest()


def text(x, rename=None, out=None):
    """One string of a tree. rename: {local name: number}, filled by first use, or None for names as written."""
    out = [] if out is None else out
    if isinstance(x, T.Loose):
        out.append(type(x).__name__ + "(")
        local = isinstance(x, T.Name) and x.where in ("local", "shared")
        for f in fields(x):
            if f.name == "at":
                continue
            v = getattr(x, f.name)
            if f.name == "given" and not v:      # a field added later: a function without entry facts keeps its old hash
                continue
            if rename is not None and (local and f.name == "id" or isinstance(x, T.Walrus) and f.name == "name"):
                out.append("$%d," % rename.setdefault(v, len(rename)))
                continue
            text(v, rename, out)
            out.append(",")
        out.append(")")
    elif isinstance(x, (tuple, list)):
        out.append("[")
        for y in x:
            text(y, rename, out)
            out.append(",")
        out.append("]")
    elif isinstance(x, (frozenset, set)):
        out.append("{" + ",".join(sorted(map(repr, x))) + "}")
    elif isinstance(x, dict):
        out.append("{" + ",".join(f"{k!r}:" + "".join(text(v, rename, [])) for k, v in sorted(x.items(), key=lambda kv: repr(kv[0]))) + "}")
    else:
        r = repr(x)
        if " object at 0x" in r and hasattr(x, "__dict__"):
            # an object with no text form of its own (an adapter's Claims): its repr is a memory address, which
            # differs between processes. Its fields are its text. Values with a real repr keep their old text.
            out.append(type(x).__name__ + "<")
            text(vars(x), rename, out)
            out.append(">")
        else:
            out.append(f"{type(x).__name__}:{r}")
    return out


def exact(x):
    return _h("".join(text(x)))


def shape(f):
    """The shape hash of a function: its parameters and locals numbered by first use, the parameters first."""
    rename = {}
    for p in f.params:
        rename.setdefault(p[0], len(rename))
    head = [[rename[p[0]], p[1], p[2]] for p in f.params]
    return _h(repr(head) + "".join(text((f.body, f.generator, sorted(rename.get(n, n) for n in f.shared)), rename)))


def subtrees(x, out=None):
    """{exact hash: node} of every node of a tree with something under it, the tree itself too."""
    out = {} if out is None else out
    if isinstance(x, T.Loose):
        if any(isinstance(getattr(x, f.name), (T.Loose, tuple)) for f in fields(x) if f.name != "at"):
            out.setdefault(exact(x), x)
        for f in fields(x):
            if f.name != "at":
                subtrees(getattr(x, f.name), out)
    elif isinstance(x, (tuple, list)):
        for y in x:
            subtrees(y, out)
    return out


class Store:
    """Subtrees kept once, by their exact hash: how much code repeats."""

    def __init__(self):
        self.kept, self.seen = {}, 0

    def add(self, x):
        got = subtrees(x)
        self.seen += len(got)
        for k, v in got.items():
            self.kept.setdefault(k, v)
        return got


def reuse_key(f, context_used, language, extra=()):
    """The key under which a result about f may be reused: its shape, the interfaces it used, the constants and
    receiver facts it saw, the language. Equal code in another context is another claim."""
    return _h(repr([shape(f), sorted(context_used.items()), sorted((k, repr(v)) for k, v in f.constants.items()),
                    "".join(text(f.me)), language.name, language.version, list(extra),
                    *(["".join(text(f.given))] if getattr(f, "given", ()) else [])]))
