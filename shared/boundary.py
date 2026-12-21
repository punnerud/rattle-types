"""What a function asks of its callers, and whether each call meets it. DESIGN.md section 11.6.

Two things cross the border between a function and the code that calls it, and both are one mechanism:

  requirements   an obligation of the callee that speaks of nothing but its parameters as they are at entry
                 (`xs[i]` needs `-len(xs) <= i < len(xs)`, `d[k]` needs `k in d`, a divisor needs `!= 0`) is stated
                 as a requirement (`Req`) in the callee's interface. Its site is `moved`. Every call of the callee
                 that the project resolves gets an obligation of the kind `requires`: the requirement with the
                 call's arguments in place of the parameters, in the state of the call
  declared types a declared parameter type is a claim. Every resolved call gets an obligation of the kind `type`
                 for each declared parameter: the argument has that type, as far as the checker's own facts about
                 the value say. Every return of a function with a declared result gets one for the returned value

Nothing is accepted in silence. Where the checker cannot tell (an argument of unknown type, a call with `*` whose
arguments cannot be matched, a default that is not known here) the site is stuck, and so unknown. A goal that can be
stated goes to AnTT like every other goal (prove.py): a kind that check.py holds of a value is a hypothesis of the
path, and the theorem is the goal from that hypothesis; a length or a key that is part of a type is a goal of its own.

This module is switched on by the adapter: only a project whose adapter can say how a call's arguments meet the
callee's parameters (`bindings`) charges its call sites (`Context.charges`). Without it nothing here runs, and a
function checked alone behaves as before.

`Ledger` adds up, over the units of a project whose results are in, what the call sites and the returns say: whether
a requirement was met at every call that the project shows, and whether a declared type was. Only then is a result
that rests on the declaration said to rest on a checked one (class `checked`, shared/assume.py).
"""
from dataclasses import dataclass
from . import check as K, tree as T
from .linear import Lin, atom, atoms
from .types import Ty

CHAIN = 3                    # a requirement is moved on through at most this many callers
ENTRY = K.ENTRY
KINDS = ("type", "requires")     # the kinds of obligation at a border. No error of the language marks where one
                                 # fails: the failure comes later, inside the callee or the caller


@dataclass(frozen=True)
class Req:
    """A requirement of a unit on its callers: if every formula of `when` holds of the arguments, `then` must.
    A formula is one of linear.py over the atoms (sort, -(2i + 1)): the number that parameter i is, and
    (sort, -(2i + 2)): its length, both as they are at entry; or ("key", i, k): the map that parameter i is has the
    key k, which is ("const", kind, text) or ("param", j)."""
    kind: str                # the kind of the obligation that it comes from: index, divisor, shift, overflow
    when: tuple
    then: tuple
    text: str = ""           # for people; not part of what it is
    depth: int = 0           # how many callers it has been moved through

    def key(self):
        return repr((self.kind, self.when, self.then))


@dataclass(frozen=True)
class Demands:
    """What the calls of one unit are charged with."""
    params: tuple            # as the tree has them
    types: dict              # parameter -> (Ty, ((class, text), ..)): its declared type
    requires: tuple          # of Req, in the order of their keys


def charges(run):
    c = run.context
    return c is not None and getattr(c, "charges", False)


def spot(at, n=None):
    """A place for a site that no node of the tree has for itself."""
    return T.Loose(at=tuple(at) + ((n,) if n is not None else ()))


def name_of(a):
    """(parameter index, is it the length) of a requirement's atom."""
    i, size = divmod(-a[1] - 1, 2)
    return i, bool(size)


# ---- the callee's side: what holds at entry, and what is asked
def entered(run, s, name, v, how):
    """A parameter at entry. Its number and its length are named, so that a condition on them can be said to a
    caller; and its map, if it is one, has every key that it had at entry until something may remove one."""
    if run.f.generator or name in run.shared:           # the body runs later, or a nested function rebinds the name
        return
    i = next(k for k, p in enumerate(run.f.params) if p[0] == name)
    for size, t in ((False, v.num), (True, s.lens.get(v.obj) if v.obj else None)):
        if t is not None and len(t.parts) == 1 and not t.const and t.parts[0][1] == 1 and t.parts[0][0] in run.entry:
            run.entry_of[t.parts[0][0]] = (i, size)
    if how != "plain" or not charges(run) or run.f.me and name == run.f.me["param"]:
        return
    if v.obj:
        run.entry_obj[v.obj] = i
    if v.key() is not None:
        run.entry_key[v.key()] = i
    if v.obj and v.kind in ("map", "any"):
        s.keys[v.obj, ENTRY] = frozenset(v.tags)


def canon(run, formulas):
    """The formulas over the parameters' own atoms, or None if one speaks of something else."""
    env = {}
    for f in formulas:
        for a in atoms(f):
            if a[0] in ("n", "z"):
                if a not in run.entry_of:
                    return None
                i, size = run.entry_of[a]
                env[a] = atom(a[0], -(2 * i + (2 if size else 1)))
    return tuple((k, t.put(env)) for k, t in formulas)


def requirement(run, kind, hyps, goals, text, hop):
    """The requirement that prove.Planner.move found: `hyps` give `goals`, all about the arguments."""
    when, then = canon(run, hyps), canon(run, goals)
    return None if when is None or then is None else Req(kind, when, then, text, hop)


def key_text(key):
    return key[2] if key[0] == "const" else "a key"


def untouched(s, o):
    """Has the map every key that it had at entry? Only while nothing that may remove a key has run: a deletion, a
    method that removes, unknown code that can reach the map, a loop that does one of these (check.py drops ENTRY
    wherever it drops a key)."""
    return (o.obj, ENTRY) in s.keys


def asked_key(run, s, site, o, j, hop=0, tags=frozenset()):
    """o[j], where the key is not known to be there. If o is a parameter's map from which nothing can have removed
    a key since entry, and j is a constant or a parameter's value at entry, then the key is asked of the callers: the
    site gets a goal that holds under that requirement. True if it did."""
    key = j if isinstance(j, tuple) else j.key()
    if not charges(run) or not o.obj or key is None or o.obj not in run.entry_obj or not untouched(s, o):
        return False
    if o.kind not in ("map", "any") or hop > CHAIN:
        return False
    d = run.entry_obj[o.obj]
    if key[0] == "const":
        ref = key
    elif key in run.entry_key:
        ref = ("param", run.entry_key[key])
    else:
        return False
    names = [p[0] for p in run.f.params]
    said = f"{key[2] if key[0] == 'const' else names[ref[1]]} in {names[d]}"
    need = Req("index", (), (("key", d, ref),), said, hop)
    guess = {K.Tag("guess", f"{o.name}: a map", o.obj, ("map",))} if o.kind == "any" else set()
    held = frozenset(s.keys.get((o.obj, ENTRY), frozenset()) | o.tags | guess | tags)
    name = ("prop", f"key {key} of {o.obj}")
    site.goals.append(K.Goal((name,), ((name, held, None),), held, s.typed, (need,), hop))
    s.keys[o.obj, key] = held                      # past this point the key was there
    return True


# ---- does a value have a declared type
def show(ty):
    if not ty.known():
        return "anything"
    out = ty.cls.rpartition(":")[2] if ty.kind == "other" and ty.cls else ty.kind
    if ty.items is not None:
        out += f"[{', '.join(map(show, ty.items))}]"
    elif ty.item is not None:
        out += f"[{show(ty.item)}{', ...' if ty.kind == 'tuple' else ''}]"
    return out + (" or none" if ty.opt else "")


def kinds_fit(have, want, bool_is_int=True):
    return have == want or want == "int" and have == "bool" and bool_is_int or want == "float" and have in ("int", "bool")


def within(have, want, bool_is_int=True):
    """Is every value of the declared type `have` one of the declared type `want`?"""
    if not want.known():
        return True
    if not have.known() or have.opt and not want.opt and want.kind != "none":
        return False
    if have.kind == "none":
        return want.opt or want.kind == "none"
    if want.kind == "none" or not kinds_fit(have.kind, want.kind, bool_is_int):
        return False
    if want.kind == "other":
        return want.cls is None or have.cls == want.cls
    if want.items is not None:
        return have.items is not None and len(have.items) == len(want.items) and all(within(a, b, bool_is_int) for a, b in zip(have.items, want.items))
    if want.item is not None:
        if have.items is not None and want.kind == "tuple":
            return all(within(a, want.item, bool_is_int) for a in have.items)
        if have.item is None or not within(have.item, want.item, bool_is_int):
            return False
    return not want.keys or have.keys is not None and set(want.keys) <= set(have.keys)


class Fit:
    """The answer of `fits`: yes under tags, with goals that still have to be proved; or no; or not known."""

    def __init__(self, how, why="", tags=(), goals=(), keys=()):
        self.how, self.why, self.tags, self.goals, self.keys = how, why, frozenset(tags), tuple(goals), tuple(keys)

    def also(self, other):
        if self.how != "yes" or other.how != "yes":
            return self if self.how != "yes" else other
        return Fit("yes", "", self.tags | other.tags, self.goals + other.goals, self.keys + other.keys)


def fits(run, s, v, ty, what="the value"):
    """Has the value v the declared type ty, by what the checker holds of v in the state s? Nothing here is a
    guess: a value of unknown type fits nothing, and a value that may be none does not fit a type without none."""
    if not ty.known():
        return Fit("yes")
    if v.kind == "none":
        return Fit("yes", tags=v.tags) if ty.opt or ty.kind == "none" else Fit("no", f"{what} is none, where {show(ty)} is declared")
    if v.kind == "any":
        if v.ty is None:
            return Fit("unknown", f"the type of {what} is not known, where {show(ty)} is declared")
        have, tags = v.ty
        if within(have, ty, run.lang.bool_is_int):
            return Fit("yes", tags=tags | v.tags)
        if have.opt and not ty.opt and within(have.sure(), ty, run.lang.bool_is_int):
            return Fit("no", f"{what} may be none ({show(have)}), where {show(ty)} is declared")
        return Fit("unknown", f"{what} is declared {show(have)}, where {show(ty)} is declared")
    if ty.kind == "none" or not kinds_fit(v.kind, ty.kind, run.lang.bool_is_int):
        return Fit("no", f"{what} is a {v.kind}, where {show(ty)} is declared")
    out = Fit("yes", tags=v.tags)
    declared = v.ty[0] if v.ty is not None and not v.ty[0].opt and v.ty[0].kind == v.kind else None
    if ty.kind == "other":
        if ty.cls is None:
            return out
        if declared is not None and declared.cls == ty.cls:
            return Fit("yes", tags=v.tags | v.ty[1])
        return Fit("unknown", f"the class of {what} is not known, where {show(ty)} is declared")
    if declared is not None and within(declared, ty, run.lang.bool_is_int):
        return Fit("yes", tags=v.tags | v.ty[1])
    if ty.kind == "tuple" and (ty.items is not None or ty.item is not None):
        if v.items is None:
            if ty.items is None or any(t.known() for t in ty.items):
                return Fit("unknown", f"the items of {what} are not known, where {show(ty)} is declared")
            n = s.length(v)                        # only the length is declared: a goal
            return Fit("yes", tags=v.tags, goals=[("eq", n - len(ty.items))])
        if ty.items is not None and len(v.items) != len(ty.items):
            return Fit("no", f"{what} is a tuple of {len(v.items)}, where {show(ty)} is declared")
        for i, x in enumerate(v.items):
            out = out.also(fits(run, s, x, ty.items[i] if ty.items is not None else ty.item, f"item {i} of {what}"))
        return out
    if ty.item is not None and not (v.kind in ("list", "set", "map") and v.obj in s.lens and s.lens[v.obj] == Lin(0)):
        return Fit("unknown", f"the items of {what} are not known, where {show(ty)} is declared")
    keys = []
    for key in ty.keys or ():                      # the keys that the type says are always there
        has = s.keys.get((v.obj, tuple(key))) if v.obj else None
        if has is None:
            return Fit("unknown", f"{what} may lack the key {key_text(tuple(key))} that {show(ty)} declares")
        keys.append((tuple(key), has))
    return Fit("yes", tags=v.tags, keys=[(v.obj, k, has) for k, has in keys])


def judge(run, s, site, got, what, tags=frozenset()):
    """A type obligation's site from the answer of `fits`: stuck, or the goals that AnTT gets. The kind that
    check.py holds of the value is a hypothesis of the path; the goal is that fact itself."""
    if got.how != "yes":
        site.stuck.append(("a mismatch: " if got.how == "no" else "") + got.why)
        return
    held = frozenset(got.tags | tags)
    name = ("prop", f"the kind of {what} at {site.at}")
    site.goals.append(K.Goal((name,), ((name, held, None),), held, s.typed))
    for f in got.goals:
        site.goals.append(K.Goal((f,), s.hyps, held, s.typed))
    for obj, key, has in got.keys:
        name = ("prop", f"key {key} of {obj}")
        site.goals.append(K.Goal((name,), ((name, has, None),), frozenset(has | held), s.typed))


# ---- the caller's side
def calling(run, s, e, vs):
    """A call of a unit of the project, in the state s after its arguments vs were evaluated and before it runs:
    one site for each declared parameter type and one for each requirement of the callee."""
    if not charges(run):
        return
    d = run.context.demands(e.fn)
    if d is None:
        return
    bind = run.context.binding(e)
    base = frozenset(K.Tag(c, t) for c, t in e.assumes)
    names = [p[0] for p in d.params]

    def value(i):
        """The value that parameter i gets, or the reason why that is not known."""
        if bind is None:
            return "the call's arguments cannot be matched to the parameters"
        b = bind.get(names[i])
        if b is None:
            return f"the parameter {names[i]} gets no argument that is seen here, or a default that is not known here"
        if isinstance(b, tuple):
            return run.const(s, b[1])
        return vs[b] if b < len(vs) else "the call's arguments cannot be matched to the parameters"

    for i, (name, _, how) in enumerate(d.params):
        claim = d.types.get(name) if how == "plain" else None
        if claim is None or not claim[0].known():
            continue
        site = run.site("type", spot(e.at, f"p{i}"))
        site.about = ("argument", e.fn, name)
        v = value(i)
        if isinstance(v, str):
            site.stuck.append(v)
        else:
            judge(run, s, site, fits(run, s, v, claim[0], f"the argument {name}"), f"the argument {name}", base)
    for n, q in enumerate(d.requires):
        site = run.site("requires", spot(e.at, f"r{n}"))
        site.about = ("requirement", e.fn, q.key(), q.text, q.kind)
        if q.then[0][0] == "key":
            _, di, ref = q.then[0]
            o, j = value(di), ref if ref[0] == "const" else value(ref[1])
            if isinstance(o, str) or isinstance(j, str):
                site.stuck.append(o if isinstance(o, str) else j)
                continue
            key = j if isinstance(j, tuple) else j.key()
            if key is None:
                site.stuck.append("the key that is passed is not known")
            elif o.kind not in ("map", "any") or not o.obj:
                site.stuck.append(f"the argument {names[di]} is no map that is known here")
            elif (o.obj, key) in s.keys:
                held = frozenset(s.keys[o.obj, key] | o.tags | base)
                name = ("prop", f"key {key} of {o.obj}")
                site.goals.append(K.Goal((name,), ((name, held, None),), held, s.typed))
            elif not asked_key(run, s, site, o, key, q.depth + 1, base):
                site.stuck.append("a map may lack the key")
            continue
        env, tags, why = {}, set(base), None
        for f in (*q.when, *q.then):
            for a in sorted(atoms(f), key=repr):
                if a[0] not in ("n", "z") or a in env:
                    continue
                i, size = name_of(a)
                v = value(i)
                if isinstance(v, str):
                    why = why or v
                    continue
                t = s.length(v) if size else s.number(v) if v.kind in ("int", "bool", "any") else None
                if t is None:
                    why = why or f"the argument {names[i]} is no {'value with a length' if size else 'number'} that is known here"
                    continue
                env[a], tags = t, tags | v.tags
        if why:
            site.stuck.append(why)
            continue
        when = tuple(((k, t.put(env)), frozenset(tags), "when") for k, t in q.when)
        when = tuple(h for h in when if h[0][1].parts or not {"le": h[0][1].const <= 0, "eq": h[0][1].const == 0, "ne": h[0][1].const != 0}[h[0][0]])
        site.goals.append(K.Goal(tuple((k, t.put(env)) for k, t in q.then), s.hyps + when, frozenset(tags), s.typed, (), q.depth + 1))


def returning(run, s, node, v):
    """A return (node is None: the end of the body, which returns none): the value has the declared result type."""
    claim = getattr(run.claims, "result", None) if run.claims is not None else None
    if claim is None or not claim[0].known() or run.f.generator:
        return
    site = run.site("type", node if node is not None else spot(run.f.at, "end"))
    site.about = ("return", getattr(run.context, "unit", None) or run.f.name)
    judge(run, s, site, fits(run, s, v, claim[0], "the returned value"), "the returned value")


# ---- over a project: what the call sites and the returns say
def claim_tags(run, pairs, origin):
    """The tags of a declared type, marked with where the declaration stands (a parameter of this unit, the result
    of a unit that is called), so that a result knows which declarations it rests on: two declarations may read the
    same. Only where the calls are charged; elsewhere they are the plain tags."""
    if not charges(run):
        return {K.Tag(c, t) for c, t in pairs}
    return {K.Tag(c, t, origin) if c in ("declared", "stub") else K.Tag(c, t) for c, t in pairs}


def known_as(run, v, claim, fn):
    """The result of a call as the callee's interface gives it, which a declaration describes as well: what the
    interface says comes first, and the declaration says the rest (the types of its items), under its own tags."""
    if charges(run) and claim is not None and v.ty is None and v.kind == claim[0].kind and not claim[0].opt:
        v.ty = (claim[0], frozenset(claim_tags(run, claim[1], ("result", fn, claim[0]))))
    return v


def rests(tags):
    """Of the tags of a proof: ((origin, class, text), ..) of the marked declarations among them. A text that an
    unmarked tag carries too is left out: then the proof also rests on a declaration that nothing checks."""
    plain = {(t.cls, t.text) for t in tags if not isinstance(t.of, tuple)}
    return tuple(sorted({(t.of, t.cls, t.text) for t in tags if isinstance(t.of, tuple) and (t.cls, t.text) not in plain}, key=repr))


def settled_type(ty):
    """Can a check at entry settle the whole claim? Not what a declaration says of the items or the keys of a
    container that can change: that they keep their type after the call is still only declared."""
    if not ty.known():
        return False
    if ty.kind in ("list", "set", "map"):
        return ty.item is None and not ty.keys
    return all(settled_type(t) for t in ty.items or ()) and (ty.item is None or settled_type(ty.item))


class Ledger:
    """The results of the units of a project that have been worked out (`add`), by what they say about other units.
    adapter.callers(unit) -> ([(caller, place of the call)], open): every call of the unit that the project resolves,
    and whether the unit may also be called where the project does not resolve the call (a callback, a call through
    a value, a method of a receiver that is not known, top-level code)."""

    def __init__(self, project):
        self.project, self.adapter = project, project.adapter
        self.done, self.sites, self.returns, self.was = set(), {}, {}, {}

    def add(self, unit, plans):
        self.done.add(unit)
        rets = self.returns.setdefault(unit, [])
        for (kind, at), r in plans.items():
            if not r.about:
                continue
            if r.about[0] == "return":
                rets.append(r)
            else:
                self.sites.setdefault((r.about[1], r.about[0], r.about[2]), {})[unit, tuple(at[:4])] = r

    def callers(self, unit):
        get = getattr(self.adapter, "callers", None)
        return get(unit) if get else ([], True)

    def count(self, unit, what, name):
        """Of the calls of `unit` that the project shows: how its argument type (what = "argument", name = the
        parameter) or its requirement (what = "requirement", name = its key) fared.
        {calls, proved, moved, unknown, not tried, unchecked: the caller's results are not in, open, assumes, followed}."""
        calls, open_ = self.callers(unit)
        got = self.sites.get((unit, what, name), {})
        out = {"calls": len(calls), "proved": 0, "moved": 0, "unknown": 0, "not tried": 0, "unchecked": 0, "open": open_, "assumes": set(),
               "followed": unit not in getattr(self.adapter, "crowded", ())}      # False: too many units use the name, and none was read
        for caller, at in calls:
            r = got.get((caller, tuple(at)[:4]))
            if caller not in self.done:
                out["unchecked"] += 1
            elif r is None:                       # the caller's check gave no site for it: never taken as met
                out["unknown"] += 1
            else:
                out[r.status if r.status in ("proved", "moved", "not tried") else "unknown"] += 1
                if r.status == "proved":
                    out["assumes"] |= {(c, f"at a call in {caller}: {t}") for c, t in r.assumptions}
        return out

    def met(self, c):
        """Every call that the project shows was proved to meet it, there is at least one, and no other can be."""
        return c["calls"] > 0 and c["proved"] == c["calls"] and not c["open"]

    def result(self, unit, ty):
        """(is the declared result of the unit proved at each of its returns, and is it within `ty`; how many
        returns; what the proofs rest on)."""
        f = self.project.tree(unit)
        claim = getattr(f.claims, "result", None) if f is not None and f.claims is not None else None
        rets = self.returns.get(unit)
        if unit not in self.done or not rets or claim is None or not settled_type(claim[0]) or not within(claim[0], ty, self.project.lang.bool_is_int):
            return False, 0, set()
        ok = all(r.status == "proved" for r in rets)
        return ok, len(rets), {(c, f"in {unit}: {t}") for r in rets for c, t in r.assumptions} if ok else set()

    def checked(self, unit, origin):
        """Is the declaration that `origin` names one that the project's own code was proved to meet? Then
        (words, what those proofs rest on), else None."""
        if origin[0] == "param":
            f = self.project.tree(unit)
            claim = (getattr(f.claims, "params", None) or {}).get(origin[1]) if f is not None and f.claims is not None else None
            c = self.count(unit, "argument", origin[1])
            if claim is None or not settled_type(claim[0]) or not self.met(c):
                return None
            return f"proved at each of the {c['calls']} calls of {unit} that the project shows", c["assumes"]
        if origin[0] == "result":
            ok, n, rest = self.result(origin[1], origin[2])
            return (f"proved at each of the {n} returns of {origin[1]}", rest) if ok else None
        return None

    def upgrade(self, unit, plans):
        """The results of a unit, where each declared type that the project's own code was proved to meet is no
        longer a bare claim: the assumption of class `declared` or `stub` becomes one of class `checked`, together
        with whatever the proofs at the calls or the returns rest on, and with the assumption that the project
        shows every call. Nothing else is touched, and nothing is ever taken away without this in its place."""
        cache = {}

        def better(origins, a):
            key = (origins, a)
            if key not in cache:
                got = [self.checked(unit, o) for o in origins]
                if not got or any(g is None for g in got):
                    cache[key] = (a,)
                else:
                    extra = set().union(*(g[1] for g in got))
                    cache[key] = (("checked", f"{a[1]}; {'; '.join(g[0] for g in got)}"),
                                  ("closed", "the project shows every call of a unit whose declared types it checks at the calls"), *sorted(extra))
            return cache[key]
        changed = False
        for key, r in plans.items():
            if r.status in ("proved", "moved", "none") and r.rests:
                by = {}
                for origin, c, t in r.rests:
                    by.setdefault((c, t), []).append(origin)
                new = set()
                for a in map(tuple, self.was.setdefault((unit, key), r.assumptions)):      # from what the proof itself rests on
                    new |= set(better(tuple(by[a]), a)) if a in by else {a}
                new = tuple(sorted(new))
                changed |= new != tuple(r.assumptions)
                r.assumptions = new
        return changed

    def settle(self, units, rounds=4):
        """`upgrade` for {unit: its results}, again while a round changes something: what a proof at a call rests on
        may itself be a declaration that is found checked. Not past `rounds`: what is left then stays a claim."""
        for _ in range(rounds):
            if not [1 for unit, plans in units.items() if self.upgrade(unit, plans)]:
                break

    def needs(self, unit, plans):
        """The units whose results `upgrade` wants for this unit: its callers (if a result rests on a parameter's
        declaration), and the callees whose declared result one of its results rests on."""
        origins = {o for r in plans.values() for o, _, _ in r.rests}
        callers = sorted({c for c, _ in self.callers(unit)[0]}) if any(o[0] == "param" for o in origins) and not self.callers(unit)[1] else []
        return callers, sorted({o[1] for o in origins if o[0] == "result"})
