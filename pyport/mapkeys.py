"""Module-level maps that nothing changes: a literal `NAME = {..}` whose every use in the project only reads it.

For such a map the keys of the literal are known wherever the module's functions read it, also after calls of unknown
code. That rests on two stated assumptions, which every result lists: the name keeps its value (`name`), and the map
is changed only where the project shows, which is nowhere (`closed`). Code outside the project that reaches the map
(`getattr(module, "NAME")`) is not seen.

The rule is by syntax, and strict. A map is frozen only if
  - its name is bound once in the module, by an assignment of a dict display whose keys are all literals, with no `**`;
  - nothing may rebind the name (`global`, a star import, `globals()` and the like, a store from another module);
  - every other place in the module where the name stands is one of: `NAME[k]` that is read, `k in NAME`,
    `NAME.get/keys/values/items/copy(..)`, `len(NAME)` and other builtins that only read, the iterable of a `for`;
  - no module of the project imports the name, star-imports the module, or reads any attribute `.NAME` (the map could
    be reached as `module.NAME` and changed there).
Anything else, such as passing the map to a function, storing it under another name, `NAME[k] = v`, `del NAME[k]`,
`NAME.update(..)`, leaves the map as it was before this rule: a map whose keys an unknown call may change.
"""
import ast

READS = {"get", "keys", "values", "items", "copy", "__contains__", "__getitem__", "__len__"}
READERS = {"len", "sorted", "list", "tuple", "set", "frozenset", "dict", "iter", "enumerate", "max", "min", "any", "all", "bool", "str", "repr", "reversed"}
KEYS = {str: "text", int: "int", bool: "bool", bytes: "bytes"}


def seen(mods):
    """Once per project: every attribute name that any module reads or writes, every (module, name) that one imports
    by name, and every module that one star-imports."""
    if getattr(mods, "_seen", None) is None:
        attrs, froms, stars = set(), set(), set()
        for info in mods.infos.values():
            for n in ast.walk(info.tree):
                if isinstance(n, ast.Attribute):
                    attrs.add(n.attr)
                elif isinstance(n, ast.ImportFrom):
                    base = info.absolute(n)
                    for a in n.names:
                        (stars.add(base) if a.name == "*" else froms.add((base, a.name)))
        mods._seen = attrs, froms, stars
    return mods._seen


def only_read(tree, name):
    """Is every use of the name in this module a read of the map, by the rule above?"""
    parents = {id(c): p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    stores = 0
    for n in ast.walk(tree):
        if isinstance(n, (ast.Global, ast.Nonlocal)) and name in n.names:
            return False
        if isinstance(n, (ast.arg,)) and n.arg == name or isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name:
            return False                                      # another thing of the same name: do not try to tell them apart
        if not isinstance(n, ast.Name) or n.id != name:
            continue
        p = parents.get(id(n))
        if not isinstance(n.ctx, ast.Load):
            stores += 1
            if stores > 1 or not isinstance(p, (ast.Assign, ast.AnnAssign)):
                return False
            continue
        g = parents.get(id(p))
        ok = isinstance(p, ast.Subscript) and p.value is n and isinstance(p.ctx, ast.Load) \
            or isinstance(p, ast.Compare) and n in p.comparators and all(isinstance(o, (ast.In, ast.NotIn)) for o in p.ops) \
            or isinstance(p, ast.Attribute) and p.value is n and p.attr in READS and isinstance(g, ast.Call) and g.func is p \
            or isinstance(p, ast.Call) and n in p.args and isinstance(p.func, ast.Name) and p.func.id in READERS and len(p.args) == 1 and not p.keywords \
            or isinstance(p, (ast.For, ast.comprehension)) and p.iter is n
        if not ok:
            return False
    return stores == 1


def frozen(mods, info):
    """{name: ("map", (length, keys, assumptions))} of the module's maps that nothing changes."""
    out = {}
    if info.star or info.dynamic or "*" in mods.open.get(info.name, ()):
        return out
    attrs, froms, stars = seen(mods)
    if info.name in stars:
        return out
    for name, value in info.loose.value.items():
        if not isinstance(value, ast.Dict) or not info.loose.once(name) or info.once(name) is None:
            continue
        if name in mods.open.get(info.name, ()) or name in attrs or (info.name, name) in froms:
            continue
        if not value.keys or not all(isinstance(k, ast.Constant) and type(k.value) in KEYS for k in value.keys):
            continue
        if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in READERS and not info.loose.builtin(n.func.id) for n in ast.walk(info.tree)):
            continue                                          # a reader's name is bound to something else here
        if not only_read(info.tree, name):
            continue
        keys = [k.value for k in value.keys]
        why = (("closed", f"the map {name} of {info.name} is changed only where the project shows, and that is nowhere"),)
        out[name] = "map", (len(set(keys)), tuple(("const", KEYS[type(k)], repr(k)) for k in keys), why)
    return out
