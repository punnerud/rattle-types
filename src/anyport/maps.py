"""Maps, dictionaries and hash tables, only read: `[text: Money]` or `[int: Money]` in a line.

What a language calls its lookups is one row of NAMES. The rest is the same for all of them:
    has     is the key there
    at      the value, where a key that is not there is an error, null or nil: it has to be shown that it is there
    or      the value, or what is said instead
    may     as `at`, but the language makes the reader say what happens without it: only inside `?? x`, `!` or a test against nil
    zero    the value, or 0, "" or false (Go)
    len     how many keys
"""
from shared import refine
from shared import tree as T

from .syntax import Refused, short, text

NAMES = {                                       # (name, number of arguments) -> what it does. "[]" is m[k]
    "python": {("[]", 1): "at", ("get", 2): "or", ("get", 1): "may"},
    "javascript": {("has", 1): "has", ("get", 1): "at", ("size", 0): "len"},
    "java": {("containsKey", 1): "has", ("get", 1): "at", ("getOrDefault", 2): "or", ("size", 0): "len"},
    "kotlin": {("containsKey", 1): "has", ("[]", 1): "may", ("get", 1): "may", ("getValue", 1): "at", ("getOrDefault", 2): "or", ("size", 0): "len"},
    "csharp": {("ContainsKey", 1): "has", ("[]", 1): "at", ("GetValueOrDefault", 2): "or", ("Count", 0): "len"},
    "cpp": {("contains", 1): "has", ("at", 1): "at", ("size", 0): "len"},
    "go": {("[]", 1): "zero"},
    "ruby": {("key?", 1): "has", ("has_key?", 1): "has", ("include?", 1): "has", ("[]", 1): "at", ("fetch", 1): "at", ("fetch", 2): "or", ("size", 0): "len", ("length", 0): "len"},
    "php": {("[]", 1): "at"},
    "swift": {("[]", 1): "may", ("count", 0): "len"},
    "rust": {("contains_key", 1): "has", ("[]", 1): "at", ("len", 0): "len"},
    "scala": {("contains", 1): "has", ("[]", 1): "at", ("apply", 1): "at", ("getOrElse", 2): "or", ("size", 0): "len"},
    "dart": {("containsKey", 1): "has", ("[]", 1): "may", ("length", 0): "len"},
    "julia": {("[]", 1): "at"},
    "powershell": {("containskey", 1): "has", ("[]", 1): "at", ("count", 0): "len"},
}
NAMES["typescript"] = NAMES["javascript"]
CALLS = {"php": {"array_key_exists": ("has", 1, 0)}, "julia": {"haskey": ("has", 0, 1), "get": ("or", 0, 1)}}      # name -> what, which argument is the map, which the key
INSIDE = {"python": ("in", "not in"), "kotlin": ("in", "!in")}
MAYBE = {"kotlin": "?:", **dict.fromkeys(("swift", "dart", "javascript", "typescript", "php"), "??")}
SURE = {"kotlin": "!!", **dict.fromkeys(("swift", "dart", "typescript"), "!")}


# ---------------------------------------------------------------- the source

def expression(s, n):
    """`k in m`, `m[k] ?? d` and `m[k]!`, which are no arithmetic."""
    name = s.p.name
    if name not in NAMES or not n.is_named or n.child_count < 2:
        return None
    k = [c for c in n.children if text(c).strip() and "comment" not in c.type]
    if len(k) == 4 and text(k[1]) == "not" and text(k[2]) == "in" and name == "python":
        k = [k[0], "not in", k[3]]
    sign = (k[1] if isinstance(k[1], str) else text(k[1]).strip()) if len(k) == 3 else None
    if sign is not None and sign in (*INSIDE.get(name, ()), MAYBE.get(name)):
        if any(s.operator(x) and not s.bracketed(x) for x in (k[0], k[2])) or n.parent is not None and s.operator(n.parent) not in (None, "and", "or") and not s.bracketed(n):
            raise Refused(n, f"{short(n)}: put parentheses around its parts")
        a, b = s.expr(k[0]), s.expr(k[2])
        if sign == MAYBE.get(name):
            return "maybe", a, b, n
        e = "inside", a, b, n
        return e if sign == "in" else ("un", "!", e, n)
    if len(k) == 2 and text(k[1]).strip() == SURE.get(name) and k[0].is_named:
        return "sure", s.expr(k[0]), n
    if name == "rust" and n.type == "reference_expression" and len(k) == 2 and n.parent is not None and n.parent.type in ("arguments", "index_expression"):
        return s.expr(k[1])                                    # &k: only a key is handed over so, and another place for it is refused by its type
    return None


# ---------------------------------------------------------------- the tree

def is_map(low, e, env):
    return e[0] == "var" and env.get(e[1], ("",))[0] == "map"


def lookup(low, e, env):
    """(what it does, map expression, key expression, other arguments) if e asks a map something, or None."""
    names = NAMES.get(low.p.name, {})
    if e[0] == "index" and is_map(low, e[1], env):
        m, name, args = e[1], "[]", (e[2],)
    elif e[0] == "method" and is_map(low, e[1], env):
        m, name, args = e[1], e[2], e[3]
    elif e[0] == "call" and e[1] in env and is_map(low, ("var", e[1]), env) and low.p.calls_index:
        m, name, args = ("var", e[1], e[-1]), "[]", e[2]
    elif e[0] == "call" and e[1] in CALLS.get(low.p.name, {}):
        how, i, j = CALLS[low.p.name][e[1]]
        if len(e[2]) != (3 if how == "or" else 2) or not is_map(low, e[2][i], env):
            return None
        return how, e[2][i], e[2][j], e[2][2:]
    elif low.p.name == "php" and e[0] == "call" and e[1] == "isset" and len(e[2]) == 1 and e[2][0][0] == "index" and is_map(low, e[2][0][1], env):
        return "has", e[2][0][1], e[2][0][2], ()
    else:
        return None
    how = names.get((name, len(args)))
    if how is None:
        raise Refused(e[-1], f"{short(e[-1])}: of a map only {', '.join(x if x != '[]' else 'm[k]' for x, _ in names)} are read")
    return how, m, args[0] if args else None, args[1:]


def key(low, k, t, env, n):
    tree, got = low.ex(k, env)
    if t == "text" and got != ("text",) or t == "int" and got[0] not in ("int", "must", "lit"):
        raise Refused(n, f"{short(n)}: the keys are {t}")
    return tree


def read(low, e, env):
    """(tree, type) of a question to a map, or None."""
    found = lookup(low, e, env)
    if found is None:
        return None
    how, m, k, rest = found
    if how == "may":
        raise Refused(e[-1], f"{short(e[-1])} may be missing: say what holds then, or test it first")
    return ask(low, how, m, k, rest, env, e[-1])


def ask(low, how, m, k, rest, env, n):
    at, (_, kt, vt) = low.at(n), env[m[1]]
    name = T.Name(m[1], "local", at=at)
    if how == "len":
        return refine.Known(T.Prim("len", (name,), at=at), "a length", (("ge", 0), ("le", 2 ** 31 - 1)), at=at), low.p.len
    tree = key(low, k, kt, env, n)
    there = T.Cmp(tree, ("in",), (name,), at=at)
    if how == "has":
        return there, ("bool",)
    from .lower import base, say, ty, whole
    item = low.known(T.Typed(T.Item(name, tree, at=at), (ty(vt), (("declared", f"the values of {m[1]} are {say(vt)}"),)), at=at), vt, n)
    if how == "at":
        return item, vt
    if how == "zero":
        other, t = T.Const(0 if whole(vt) else "" if vt == ("text",) else False, at=at), ("lit",) if whole(vt) else vt
    else:
        other, t = low.ex(rest[0], env)
    if whole(vt) and whole(t):
        return T.Choose(there, item, other, at=at), vt if t == vt else low.widen(base(vt), t, n)
    if vt != t:
        raise Refused(n, f"{short(n)}: the values are {say(vt)}, and it gives {say(t)} where the key is not there")
    return T.Choose(there, item, other, at=at), vt


def maybe(low, e, env):
    """m[k] ?? d"""
    found = lookup(low, e[1], env)
    if found is None or found[0] not in ("may", "at"):
        raise Refused(e[-1], f"{short(e[-1])}: this is read only for a value of a map")
    return ask(low, "or", found[1], found[2], (e[2],), env, e[-1])


def sure(low, e, env):
    """m[k]!"""
    found = lookup(low, e[1], env)
    if found is None or found[0] not in ("may", "at"):
        raise Refused(e[-1], f"{short(e[-1])}: this is read only for a value of a map")
    return ask(low, "at", found[1], found[2], (), env, e[-1])


def inside(low, e, env):
    if not is_map(low, e[2], env):
        raise Refused(e[-1], f"{short(e[-1])}: this is read only for a key of a map")
    return ask(low, "has", e[2], e[1], (), env, e[-1])


def against_nothing(low, e, env):
    """m[k] != nil, as a tree; None if e is something else."""
    x = e[3] if e[2][0] == "none" else e[2]
    found = lookup(low, x, env) if x[0] in ("index", "method", "call") else None
    if found is None or found[0] != "may":
        return None
    tree, _ = ask(low, "has", found[1], found[2], (), env, e[-1])
    return tree if e[1] == "!=" else T.Un("not", tree, at=low.at(e[-1]))


def boxed(low, e, env):
    """Java: is it an object with a number in it, as a map gives?"""
    return boxed(low, e[2], env) and boxed(low, e[3], env) if e[0] == "if" else e[0] == "method" and is_map(low, e[1], env) and e[2] in ("get", "getOrDefault")
