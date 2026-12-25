"""Hashes and fingerprints of Python functions. Parses only; never imports or runs the code.

Two different things, never mixed:

- **hash**: the exact identity of a whole function tree (SHA-256, 32 bytes). Validations are looked up by hash only.
- **fingerprint**: up to 50 subtree features (blake2b, 8 bytes each), used to find *similar* code. Approximate.

The serialization is our own text over Python's `ast`: node type names, field names and values, with `ctx`,
`kind` and `type_comment` left out, and fields that are None or an empty list left out too. The last rule keeps the
text the same when a newer Python adds a field with an empty default (as 3.12 did with `type_params`).
"""
import ast
import hashlib

FORMAT = "rattle-types/index/py-ast-1"
SKIP = {"ctx", "kind", "type_comment"}
NAMES = {"id", "arg", "attr", "asname", "module", "name", "names", "rest", "kwd_attrs"}
EXACT, NUMBERED, SHAPE = 0, 1, 2              # feature kinds; NUMBERED: local names numbered by first use
KINDS = ("exact", "numbered", "shape")
MIN_NODES = 3                                 # a feature is a subtree of at least this many nodes
FP_SIZE = 50                                  # features stored per function
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def ser(n, mode, locs, mp, out, top=False):
    """Append the text of node `n` to `out`. mode EXACT keeps everything; NUMBERED writes local names as $0, $1, ...
    in order of first use (so a-b and b-a differ); SHAPE drops all names and constants. With `top`, the function's
    own name is left out (NUMBERED, SHAPE), so a renamed copy has the same shape."""
    out.append(type(n).__name__)
    for f, v in ast.iter_fields(n):
        if f in SKIP or v is None or v == []:
            continue
        if top and mode and f == "name":
            continue
        out.append(f)
        for x in v if isinstance(v, list) else [v]:
            if isinstance(x, ast.AST):
                ser(x, mode, locs, mp, out)
            elif mode == NUMBERED and f in ("id", "arg") and x in locs:
                out.append("$%d" % mp.setdefault(x, len(mp)))
            elif mode == SHAPE and (f in NAMES or f == "value"):
                out.append("_")
            else:
                out.append(repr(x))
        out.append(";")
    out.append(")")
    return out


def text(n, mode=EXACT, locs=frozenset(), top=False):
    return "\x1f".join(ser(n, mode, locs, {}, [], top))


def body_of(fn):
    """The statements without the docstring: a docstring is not part of the identity (as in pyport's core)."""
    b = fn.body
    return b[1:] if len(b) > 1 and ast.get_docstring(fn, clean=False) is not None else b


def local_names(fn):
    """Parameters and names stored in the function: what may be renamed without changing the meaning."""
    return {a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)} | \
           {x.id for x in ast.walk(fn) if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del))}


def without_doc(fn):
    """A shallow copy of the def whose body has no docstring."""
    g = type(fn)(**{f: getattr(fn, f, None) for f in fn._fields})
    g.body = body_of(fn)
    return g


def _sha(tag, s):
    return hashlib.sha256(f"{FORMAT}/{tag}\0".encode() + s.encode("utf-8", "surrogatepass")).digest()


def exact_hash(fn):
    """SHA-256 of the whole def: decorators, name, parameters, return annotation, body without docstring."""
    return _sha("exact", text(without_doc(fn)))


def shape_hash(fn, locs=None):
    """SHA-256 of the def with local names numbered by first use and its own name left out: a pure rename keeps it."""
    return _sha("shape", text(without_doc(fn), NUMBERED, local_names(fn) if locs is None else locs, top=True))


def fhash(kind, s):
    return hashlib.blake2b(bytes([kind]) + s.encode("utf-8", "surrogatepass"), digest_size=8).digest()


def features(fn, locs=None):
    """{feature hash: region}: every subtree of MIN_NODES+ nodes of the body, in the three kinds. The region is the
    index of the top-level statement it lies in. A kind is added only where its text differs from the kind before
    it, so a subtree without local names is not counted twice."""
    locs = local_names(fn) if locs is None else locs
    out = {}
    for i, st in enumerate(body_of(fn)):
        for n in ast.walk(st):
            if sum(1 for _ in ast.walk(n)) < MIN_NODES:
                continue
            prev = None
            for m in (EXACT, NUMBERED, SHAPE):
                s = text(n, m, locs)
                if s != prev:
                    out.setdefault(fhash(m, s), i)
                prev = s
    return out


def bucket(df):
    """Document frequency in log2 buckets (1, 2-3, 4-7, ...), 0 for absent. Ranks churn little as a corpus grows."""
    return min(15, df.bit_length())


def spread(feats, rank, k=FP_SIZE):
    """Pick up to k features, rarest first, round robin over the top-level statements, so that one long statement
    does not take all places. `rank(h)` is a sort key (bucket, hash), or None if the feature is not known.
    The order of the result is the rank."""
    regions = {}
    for h, r in feats.items():
        key = rank(h)
        if key is not None:
            regions.setdefault(r, []).append((key, h))
    lists = sorted(sorted(v) for v in regions.values())
    out, i = [], 0
    while len(out) < k and any(i < len(v) for v in lists):
        out += [v[i][1] for v in lists if i < len(v)]
        i += 1
    return out[:k]


def nodes(n):
    return sum(1 for _ in ast.walk(n))


def functions(tree):
    """(qualified name, def node) for every function, methods and nested ones included, in source order. A name
    defined twice in one scope gets a ' for each repeat, as in pyport/lock.py."""
    out, seen = [], set()

    def go(n, prefix):
        for c in ast.iter_child_nodes(n):
            if isinstance(c, ast.ClassDef):
                go(c, prefix + c.name + ".")
            elif isinstance(c, DEFS):
                q = prefix + c.name
                while q in seen:
                    q += "'"
                seen.add(q)
                out.append((q, c))
                go(c, q + ".<locals>.")
            else:
                go(c, prefix)
    go(tree, "")
    return out


def parse(source):
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(source)
