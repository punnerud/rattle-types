"""Planted faults in the checking path: forgetting too little, wrong goals and facts, wrong trusted entries, and a helper
or prover that says yes too easily. Each must be caught by a check of looser.py."""
import dataclasses
from pyport import lang, lock
from shared import check as K, linear, prove as P, tree as T

real_forget, real_changed, real_escape, real_bound, real_havoc = K.State.forget, K.State.changed, K.State.escape, K.bound, K.Run.havoc
real_index, real_fetch, real_made = K.Run.index, K.Run.fetch, K.Run.made


def keeps(part):
    """forget, but one kind of thing survives unknown code."""
    def forget(self, under=None, everything=False, spare=None):
        old = {p: dict(getattr(self, p)) for p in ("env", "lens", "keys", "attrs")}
        real_forget(self, under, everything, spare)
        if under is not None:
            return
        if part == "shared":
            self.env = old["env"]
        elif part == "lists":
            self.lens.update({o: t for o, t in old["lens"].items() if self.kind[o] == "list"})
        elif part == "unknown":
            self.lens.update({o: t for o, t in old["lens"].items() if self.kind[o] == "any"})
        elif part == "module":
            self.attrs = {k: v for k, v in old["attrs"].items() if k[0] == "module"}
        elif part == "attrs":
            self.attrs = {k: v for k, v in old["attrs"].items() if k[0] != "module"}
        else:
            self.keys = old["keys"]
    return forget


def no_tag(self, under=None, everything=False, spare=None):
    if under is None:
        real_forget(self, under, everything, spare)


def spare_unescaped(self, under=None, everything=False, spare=None):
    real_forget(self, under, False, spare)


def own_length(self, v, length):
    self.lens[v.obj], self.kind[v.obj] = length, v.kind


def quiet_made(self, s, kind, items, vs):
    old = s.escaped
    out = real_made(self, s, kind, items, vs)
    s.escaped = old
    return out


def blind_bound(kind):
    import copy

    def bound(nodes):
        out = real_bound(nodes)
        for x in T.walk(nodes):
            if isinstance(x, kind):
                out -= real_bound([x]) if not isinstance(x, (T.Try, T.For)) else set()
        return out
    return bound


def upper_only(self, s, e, o, j):
    n = len(site.goals) if (site := self.site("index", e)) else 0
    real_index(self, s, e, o, j)
    for g in site.goals[n:]:
        g.formulas = g.formulas[-1:]


def one_more(self, s, seq, k):
    """The range's last item is its end."""
    if seq.kind == "range" and not seq.data[2].parts and seq.data[2].const > 0:
        a, b, c = seq.data
        seq = seq.but(data=(a, b + 1, c))
    return real_fetch(self, s, seq, k)


def entry(table, key, **kw):
    return table, key, dataclasses.replace(table[key], **kw)


M = lang.PYTHON.methods
FAULTS = [  # (what, the changes, the checks that may catch it)
    ("forget keeps names that a nested function rebinds", [(K.State, "forget", keeps("shared"))]),
    ("forget keeps the length of lists", [(K.State, "forget", keeps("lists"))]),
    ("forget keeps the length of values of unknown type, with no assumption", [(K.State, "forget", keeps("unknown"))]),
    ("forget keeps module-level names", [(K.State, "forget", keeps("module"))]),
    ("forget keeps attributes", [(K.State, "forget", keeps("attrs"))]),
    ("forget keeps the keys of maps", [(K.State, "forget", keeps("keys"))]),
    ("forget ignores operators instead of listing the assumption", [(K.State, "forget", no_tag)]),
    ("forget spares local objects where a block was cut short", [(K.State, "forget", spare_unescaped)]),
    ("a change is not seen through another name", [(K.State, "changed", own_length)]),
    ("what is put in a container does not escape", [(K.Run, "made", quiet_made)]),
    ("nothing escapes", [(K.State, "escape", lambda self, v: None)]),
    ("a handler starts with the names as before the block", [(K.Run, "havoc", lambda self, s, nodes: (s.forget(everything=True), s)[1])]),
    ("a loop does not see x += 1", [(K, "bound", blind_bound(T.Aug))]),
    ("a loop does not see x = 1", [(K, "bound", blind_bound(T.Assign))]),
    ("the lower bound of an index is no goal", [(K.Run, "index", upper_only)]),
    ("a range reaches its end", [(K.Run, "fetch", one_more)]),
    ("a map is taken for a list", [(K.Run, "put", lambda self, s, node, o, j, v: (self.index(s, node, o.but(kind="list"), j), [s])[1])]),
    ("an unknown container is a list, with no assumption", [(K, "SIZE", ()), (K.Tag, "__eq__", lambda a, b: True), (K.Tag, "__hash__", lambda a: 0)]),
    ("find never says -1", [entry(M, ("text", "find"), value=(0, "self"))]),
    ("pop changes nothing", [entry(M, ("list", "pop"), change=None)]),
    ("split gives two parts", [entry(M, ("text", "split by a literal"), length=(2, None))]),
    ("strip gives a longer text", [entry(M, ("bytes", "strip"), length=("self", None))]),
    ("the helper says yes to everything", [(linear, "clash", lambda fs, splits=6: True), (P, "clash", lambda fs, splits=6: False)]),
    ("a remainder by a negative number is positive", [(linear, "facts", (lambda real: lambda found: real(found) + [-linear.atom(*a) for a in found if a[0] == "rem"])(linear.facts))]),
    ("the lock file does not compare the obligations", [(lock, "stale", lambda lock, sources: [])]),
    ("the lock file says proved if anything is", [(lock, "verdict", lambda obs: "proved" if any(o["result"] == "proved" for o in obs or ()) else "not proved")]),
    ("what AnTT refuses counts as accepted", [(P, "admitted", lambda d: True)]),
]
