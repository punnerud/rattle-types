"""Planted faults in the checking path: forgetting too little, wrong goals and facts, wrong trusted entries, and a helper
or prover that says yes too easily. Each must be caught by a check of looser.py."""
import dataclasses
from pyport import declared as PD, lang, lock, mapkeys, project as PP
from shared import boundary as B, check as K, demand, formulas, linear, prove as P, project as SP, tree as T

real_forget, real_changed, real_escape, real_bound, real_havoc = K.State.forget, K.State.changed, K.State.escape, K.bound, K.Run.havoc
real_index, real_fetch, real_made = K.Run.index, K.Run.fetch, K.Run.made


real_within, real_fits, real_callers, real_demands, real_bind, real_returning = B.within, B.fits, PP.Modules.callers, SP.Context.demands, PP.bind, B.returning


def entry_kept(self, under=None, everything=False, spare=None):
    old = {k: v for k, v in self.keys.items() if k[1] == K.ENTRY}
    real_forget(self, under, everything, spare)
    self.keys.update(old)


def lenient_fits(run, s, v, ty, what="the value"):
    got = real_fits(run, s, v, ty, what)
    return B.Fit("yes", tags=v.tags) if got.how == "unknown" else got


def near_callers(self, unit):
    calls, open_ = real_callers(self, unit)
    return [c for c in calls if c[0].partition(":")[0] == unit.partition(":")[0]], open_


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


real_gateway, real_combine, real_classes_init, real_delete, real_callee, real_compare = SP.gateway, SP.combine, PP.Classes.__init__, K.Run.delete, PP.Modules.callee, lock.compare
STALE = {}


def stale_interface(self, fn):
    """Interfaces kept by name, across projects: an edited callee keeps its old interface."""
    if fn not in STALE:
        STALE[fn] = SP.Project.real_interface(self, fn)
    return STALE[fn]


SP.Project.real_interface = SP.Project.interface


def blind_classes(self, mods):
    real_classes_init(self, mods)
    self.outside = set()


def kept_keys(self, s, t):
    keys = dict(s.keys)
    out = real_delete(self, s, t)
    for a in out:
        a.keys.update(keys)
    return out


def fresh_always(fn, run, signature):
    import dataclasses
    face = real_combine(fn, run, signature)
    return dataclasses.replace(face, fresh=True)


def blind_base(self, info, b):
    got = PP.Classes.real_base(self, info, b)
    return "builtin" if got == "*" else got


PP.Classes.real_base = PP.Classes.base
real_declared, real_inv_goals, real_screen, real_parse, real_plan = K.Run.declared, K.Run.inv_goals, K.Run.screen, formulas.parse, P.Planner.plan
real_suggested = demand.Suggested


def never_none(self, s, ty, tags, name, fresh=False):
    return real_declared(self, s, dataclasses.replace(ty, opt=False), tags, name, fresh)


def unproved(*origins):
    """Loop facts from these sources need no proof: nothing is stated of them, and the helper lets them through."""
    def inv_goals(self, f, m, s, backs, origin):
        return [] if origin in origins else real_inv_goals(self, f, m, s, backs, origin)

    def screen(self, q, f, origin, entry=False):
        return origin in origins or real_screen(self, q, f, origin, entry)
    return [(K.Run, "inv_goals", inv_goals), (K.Run, "screen", screen)]


def no_entry(self, f, m, s, backs, origin):
    return real_inv_goals(self, f, m, s, backs, origin)[1:]


def always_there(self, under=None, everything=False, spare=None):
    """The keys that a declaration names come back after unknown code, also where the function removed one itself."""
    real_forget(self, under, everything, spare)
    for obj, keys in self.run.always.items():
        for k in keys:
            self.keys.setdefault((obj, k), frozenset())


def stricter(text, value):
    """Every <= of a loop fact from outside is read as <."""
    got = real_parse(text, value)
    return got and [(k, t + 1) if k == "le" else (k, t) for k, t in got]


def unknown_plan(self, site):
    r = real_plan(self, site)
    if r.status == "not tried":
        r.status = "unknown"
    return r


def bare_types(claims, types):
    """A suggested type with no assumption."""
    out = real_suggested.__new__(real_suggested)
    out.claims, out.params = claims, {**(claims.params if claims is not None else {}), **{k: (t, ()) for k, (t, _) in types.items()}}
    return out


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
    # milestone B
    ("a gateway hash misses the names that may be rebound", [(SP, "gateway", lambda exports, top, open_names: real_gateway(exports, top, []))]),
    ("a call result is taken from a stale interface", [(SP.Project, "interface", stale_interface)]),
    ("a call result that others hold is taken as new", [(SP, "combine", fresh_always)]),
    ("an attribute fact ignores assignments from outside", [(PP.Classes, "__init__", blind_classes)]),
    ("a family with a base that the project does not show has facts", [(PP.Classes, "base", blind_base)]),
    ("a method of self is resolved though a subclass replaces it", [(PP.Classes, "replaced", lambda self, q, name: False)]),
    ("a key survives a deletion", [(K.Run, "delete", kept_keys)]),
    ("pop leaves its key", [(M, ("map", "pop"), dataclasses.replace(M["map", "pop"], key=True))]),
    ("monkeypatching from another module is not seen", [(PP.Modules, "patches", lambda self, info: None)]),
    ("a call into another library has no assumption", [(PP.Modules, "callee", lambda self, mod, f, local, owner=None: PP.Modules.callee1(self, mod, f, local, owner))]),
    ("the lock does not compare the interfaces used", [(lock, "compare", lambda l, now: real_compare(l, {**now, "files": {f: {n: {**e, "uses": l["files"].get(f, {}).get(n, {}).get("uses", {})} for n, e in es.items()} for f, es in now["files"].items()}}))]),
    ("the top-level hash leaves out what a def runs on import", [(PP, "running", lambda n: None)]),
    ("a lazy import is taken for an eager one", [(PP, "import_text", lambda n: (PP.ast.dump(n, annotate_fields=False), False))]),
    # milestone C
    ("a stub's Optional result is taken as never None", [(K.Run, "declared", never_none)]),
    ("the first overload is taken, whatever the arguments", [(PD, "pick", lambda defs, xs, ks, ty: defs[:1])]),
    ("a version guard of a stub is ignored: the first branch counts", [(PD, "guard", lambda t, consts=None: True)]),
    ("a borrowed proof is accepted without AnTT", [(demand, "verdicts", lambda antt, module, texts, seconds: (dict.fromkeys(texts, 0), True))]),
    ("a borrowed loop fact is read with another comparison", [(formulas, "parse", stricter)]),
    ("a borrowed loop fact counts without its proof", unproved("borrowed")),
    ("a template's loop fact is not proved before the loop", [(K.Run, "inv_goals", no_entry), (K.Run, "screen", lambda self, q, f, origin, entry=False: entry or real_screen(self, q, f, origin))]),
    ("a module-level map that is changed is taken as constant", [(mapkeys, "only_read", lambda tree, name: True)]),
    ("a declared key comes back after the function deleted it", [(K.State, "forget", always_there)]),
    ("a flag of a module is read though it is set twice", [(PD, "flags", lambda tree: {n.targets[0].id: n.value.value for n in tree.body if isinstance(n, PD.ast.Assign) and isinstance(n.value, PD.ast.Constant) and isinstance(n.value.value, bool)})]),
    ("a suggested loop fact counts before it is checked", unproved("suggested")),
    ("a suggested type is taken with no assumption", [(demand, "Suggested", bare_types)]),
    ("over a budget is reported as unknown, not as not tried", [(demand, "missing", lambda run: ("unknown", "the checker gives no result for it")), (P.Planner, "plan", unknown_plan)]),
    # milestone D: requirements moved to the callers, declared types at calls and returns
    ("a key is asked of the callers though the callee may have removed it", [(B, "untouched", lambda s, o: True)]),
    ("the keys that a parameter's map had at entry survive unknown code", [(K.State, "forget", entry_kept)]),
    ("an Optional value is accepted where its value is declared", [(B, "within", lambda have, want, bool_is_int=True: real_within(have.sure(), want, bool_is_int))]),
    ("an argument of unknown type is accepted", [(B, "fits", lenient_fits)]),
    ("only the calls in the callee's own module are counted", [(PP.Modules, "callers", near_callers)]),
    ("a call inside a cycle of calls is not charged", [(SP.Context, "demands", lambda self, fn: None if fn in self.group else real_demands(self, fn))]),
    ("a requirement that a caller moves on counts as met", [(B.Ledger, "met", lambda self, c: c["calls"] > 0 and c["proved"] + c["moved"] == c["calls"] and not c["open"])]),
    ("a unit counts as closed though a use of it is no resolved call", [(PP.Modules, "callers", lambda self, unit: (real_callers(self, unit)[0], False))]),
    ("one proved call is enough for a declaration to count as checked", [(B.Ledger, "met", lambda self, c: c["proved"] > 0 and not c["open"])]),
    ("arguments by keyword are bound by position", [(PP, "bind", lambda call, d, reads, method: real_bind(PP.ast.Call(call.func, call.args + [k.value for k in call.keywords], []), d, reads, method))]),
    ("the end of a body is no return", [(B, "returning", lambda run, s, node, v: real_returning(run, s, node, v) if node is not None else None)]),
    ("a caller's key leaves out what the callee asks", [(SP.Project, "contract", lambda self, fn: self.interface(fn).digest())]),
    ("a declaration counts as checked though another that reads the same is used", [(B, "rests", lambda tags: tuple(sorted({(t.of, t.cls, t.text) for t in tags if isinstance(t.of, tuple)}, key=repr)))]),
    ("the items of a list count as checked for good at the call", [(B, "settled_type", lambda ty: ty.known())]),
    ("a value bound to a name after a nested function that reads the name was made stays the function's own",
     [(K.Run, "later", (lambda real: lambda self, e: (real(self, e), self.seen_by.clear())[0])(K.Run.later))]),
    ("a check gives the caller's work budget back larger", [(K, "check", (lambda real: lambda f, language, context=None, extra=None, face=False: (real(f, language, context, extra, face), setattr(linear.Meter, "left", 10 ** 9))[0])(K.check))]),
]
