"""Content hashes of the core AST, and what must be rechecked after an edit. See DESIGN.md section 6.

The hashes see the core and nothing else, so an edit that only touches the residual (comments, layout,
docstrings, literal spelling) changes none of them. Names are part of the core: renaming a local variable
changes the body hash. That is deliberate (it can only cause a recheck too many, never one too few).
"""
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from . import core as C

FORMAT = "core-1"          # bump when the serialization or a node's shape changes


def canonical(x):
    """The one byte string of a core tree: no spaces, fixed field order, read back by from_json."""
    return json.dumps(C.to_json(x), separators=(",", ":"), ensure_ascii=True).encode()


def digest(tag, data):
    """The tag keeps an interface, a body and a key from ever being hashed as the same bytes."""
    return hashlib.sha256(f"{FORMAT}/{tag}\0".encode() + data).hexdigest()


def callees(x):
    """The module functions that a tree calls."""
    if isinstance(x, tuple):
        return set().union(*map(callees, x))
    if not hasattr(x, "__dataclass_fields__"):
        return set()
    own = {x.fn} if isinstance(x, C.Call) else set()
    return own.union(*(callees(getattr(x, f)) for f in x.__dataclass_fields__))


def files_digest(tag, *names):
    """The tools' versions are their texts, so nobody has to remember to raise a number."""
    here = os.path.dirname(os.path.abspath(__file__))
    data = []
    for name in names:
        with open(os.path.join(here, name), "rb") as f:
            data.append([name, hashlib.sha256(f.read()).hexdigest()])
    return digest(tag, json.dumps(data).encode())


VERSIONS = {"translator": files_digest("tool", "core.py", "front.py", "layout.py", "index.py", "lock.py"),
            "checker": files_digest("tool", "check.py"),
            "model": files_digest("tool", "evaluate.py", "../antt/src/Core.antt", "../antt/src/Eval.antt"),
            "trusted": files_digest("tool", "trusted.json", "lang.py"),
            "obligations": files_digest("tool", "loose.py", "refute.py", "project.py", "declared.py", "mapkeys.py",
                                        *(f"../shared/{n}.py" for n in ("tree", "linear", "check", "prove", "project", "demand", "borrow", "templates", "formulas", "assume", "types")),
                                        "../antt/src/Floor.antt")}
LANGUAGE = {"language": "python", "language version": ".".join(map(str, sys.version_info[:3]))}     # fields of every key


@dataclass(frozen=True)
class Entry:
    interface: str    # name, parameters with types, return type, contract
    body: str
    calls: tuple      # sorted names; the function itself is among them if it is recursive


def index(module, contracts=None):
    """name -> Entry. `contracts` (name -> a JSON value) is the slot for the next stage."""
    out = {}
    for f in module.funcs:
        iface = json.dumps([C.to_json((f.name, f.params, f.ret)), (contracts or {}).get(f.name)],
                           separators=(",", ":"), sort_keys=True).encode()
        out[f.name] = Entry(digest("interface", iface), digest("body", canonical(f.body)),
                            tuple(sorted(callees(f.body))))
    return out


def key(idx, name, versions=None):
    """The full key under which a result about one function may be reused."""
    e = idx[name]
    parts = {"interface": e.interface, "body": e.body,
             "callees": {g: idx[g].interface for g in e.calls},
             **LANGUAGE, **VERSIONS, **(versions or {})}
    return digest("key", json.dumps(parts, sort_keys=True, separators=(",", ":")).encode())


def recheck(old, new, versions_old=None, versions_new=None):
    """The functions of `new` whose key is not the one they had in `old`."""
    return {n for n in new if n not in old or key(old, n, versions_old) != key(new, n, versions_new)}
