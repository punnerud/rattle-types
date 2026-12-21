"""Many functions in many modules: interfaces, the order in which they are worked out, and gateways.

Nothing here reads a language. An adapter gives a `Project` the checking tree of each unit (a function or method, by its
qualified name `module:name`), with every call that it could resolve as a `tree.Call`. This module then gives each unit

  own        its obligations, worked out by check.py on its own tree (prove.py turns them into results)
  interface  what a caller may take from it: the kind of its result, and bounds that check.py computed as constants at
             every return. Never the helper's opinion, so no proof is needed for it beyond the trust in check.py. Its
             assumptions come with it, and are listed in every result that uses it

and each module a gateway: one hash of the interfaces that other modules use, of the top-level code that does more than
define names, and of every name that may be rebound. If a gateway is unchanged, nothing outside the module is worked out
again. DESIGN.md section 11.1.

A call inside its own cycle of calls is "not tried": the interface of a recursive function is not used for its own
calls (that would need the induction of DESIGN.md 10.1). "not tried" differs from "unknown": unknown means it was worked
out, and nothing is known.

THE BORDER (the second half of this file; it was written as a module of its own, and is here because the
command-line tool is built from a fixed list of modules). What a function asks of its callers, and whether each call meets it. DESIGN.md section 11.6.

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

It is switched on by the adapter: only a project whose adapter can say how a call's arguments meet the
callee's parameters (`bindings`) charges its call sites (`Context.charges`). Without it nothing here runs, and a
function checked alone behaves as before.

`Ledger` adds up, over the units of a project whose results are in, what the call sites and the returns say: whether
a requirement was met at every call that the project shows, and whether a declared type was. Only then is a result
that rests on the declaration said to rest on a checked one (class `checked`, shared/assume.py).
"""
import hashlib
import json
from dataclasses import dataclass, field
from . import check as K, tree as T
from .linear import Lin, Meter, atom, atoms
from .types import Ty

FORMAT = "project-1"
pack = lambda x: json.dumps(x, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode()


def digest(tag, x):
    return hashlib.sha256(f"{FORMAT}/{tag}\0".encode() + pack(x)).hexdigest()


@dataclass(frozen=True)
class Interface:
    """What a caller may take from a call of `fn`. status: known, unknown or not tried."""
    fn: str
    status: str
    kind: str = "any"
    length: tuple = (None, None)      # constant bounds of the length of a sized result
    value: tuple = (None, None)       # constant bounds of an int result
    fresh: bool = False               # every result is a new object that nothing else holds
    assumes: tuple = ()               # (class, text) of what the facts rest on, the callee's own assumptions
    why: str = ""
    signature: tuple = ()             # the parameters, as the tree has them

    def facts(self):
        return [self.status, self.kind, list(self.length), list(self.value), self.fresh, [list(a) for a in self.assumes]]

    def digest(self):
        """The interface hash: the signature and the facts. A changed body with the same facts gives the same hash."""
        return digest("interface", [[list(p) for p in self.signature], self.facts()])

    def sig(self):
        low, high = self.length
        return T.Sig(self.kind if self.kind in T.KINDS else "any", (0 if low is None else low, high), self.value)

    def known(self):
        return self.status == "known" and self.kind != "any"


def unknown(fn, why, status="unknown", signature=()):
    return Interface(fn, status, why=why, signature=signature)


def summary(run, s, v):
    """What one return gives: (kind, length, value, fresh, tags). Only what check.py holds as a constant."""
    kind, length, value = v.kind if v.kind in T.KINDS and v.kind != "range" else "any", None, None
    tags = set(v.tags)
    if kind == "tuple" and v.items is not None:
        length = len(v.items)
    elif kind in ("text", "bytes") and v.const is not None:
        length = len(v.const)
    elif kind in K.SIZED and v.obj in s.lens:
        t = s.lens[v.obj]
        tags |= run.tags(t)
        length = t.const if not t.parts else None
    if kind == "int" and v.num is not None:
        tags |= run.tags(v.num)
        if not v.num.parts:
            value = (v.num.const, v.num.const)
        elif v.num.const >= 0 and all(a[0] == "n" and k > 0 for a, k in v.num.parts):
            value = (0, None)                      # a sum of naturals: lengths and counts
    if kind == "bool":
        value = (0, 1)
    fresh = v.obj is None or v.obj not in s.escaped
    return kind, length, value, fresh, frozenset(tags)


def combine(fn, run, signature):
    """The interface of a function from what check.py saw at its returns."""
    if getattr(run, "too_large", False):
        return unknown(fn, "too large for the checker", "not tried", signature)
    if run.f.generator:
        return Interface(fn, "known", "other", fresh=True, signature=signature, why="a generator or coroutine")
    rets = run.returns
    if not rets:
        return Interface(fn, "known", "none", why="it never returns", signature=signature)
    kinds = {r[0] for r in rets}
    kind = kinds.pop() if len(kinds) == 1 else "int" if kinds <= {"int", "bool"} else "any"
    if kind == "any":
        return unknown(fn, "its returns differ in kind, or are not known", signature=signature)
    lens = [r[1] for r in rets]
    length = (min(lens), max(lens)) if kind in K.SIZED and None not in lens else (None, None)
    vals = [r[2] for r in rets]
    value = (None, None)
    if kind in ("int", "bool") and None not in vals:
        lows, highs = [v[0] for v in vals], [v[1] for v in vals]
        value = (None if None in lows else min(lows), None if None in highs else max(highs))
    tags = frozenset().union(*(r[4] for r in rets))
    assumes = tuple(sorted({(t.cls, f"in {fn}: {t.text}") for t in tags}))
    return Interface(fn, "known", kind, length, value, all(r[3] for r in rets), assumes, signature=signature)


def components(graph, roots):
    """Tarjan's strongly connected components of what the roots reach, without recursion; callees first."""
    num, low, stack, on, out = {}, {}, [], set(), []
    for root in roots:
        work = [(root, iter(sorted(graph(root))))] if root not in num else []
        while work:
            v, rest = work[-1]
            if v not in num:
                num[v] = low[v] = len(num)
                stack.append(v)
                on.add(v)
            for w in rest:
                if w not in num:
                    work.append((w, iter(sorted(graph(w)))))
                    break
                if w in on:
                    low[v] = min(low[v], num[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == num[v]:
                    group = set()
                    while v not in group:
                        group.add(stack.pop())
                    on -= group
                    out.append(frozenset(group))
    return out


def calls(f):
    """The units that a tree calls, as the adapter resolved them."""
    return {x.fn for x in T.walk(f.body) if isinstance(x, T.Call)}


class Project:
    """The units of a program, and their interfaces, worked out on demand and from the bottom up.

    adapter.tree(fn) gives the checking tree of a unit or None, adapter.module(fn) the module that it belongs to."""

    def __init__(self, adapter, language):
        self.adapter, self.lang = adapter, language
        self.trees, self.faces, self.groups, self.runs = {}, {}, {}, {}
        self.own = {}                              # unit -> the nodes that its interface's run took: a count, not seconds
        self.reqs = {}                             # unit -> {key: Req} that it asks of its callers; None: not settled
        self.charges = hasattr(adapter, "binding")       # does the adapter say how a call's arguments meet the parameters?

    def tree(self, fn):
        if fn not in self.trees:
            self.trees[fn] = self.adapter.tree(fn)
        return self.trees[fn]

    def edges(self, fn):
        f = self.tree(fn)
        return calls(f) if f is not None else set()

    def interface(self, fn):
        """The interface of fn, working out what it rests on first."""
        if fn in self.faces:
            return self.faces[fn]
        for group in components(self.edges, [fn]):
            for g in sorted(group):
                if g in self.faces:
                    continue
                f = self.tree(g)
                if f is None:
                    self.faces[g] = unknown(g, "the adapter has no tree for it")
                    continue
                if self.below(group) > K.TREE:           # the budget of an interface tree: not tried, and not run
                    self.faces[g] = unknown(g, "the interfaces below it are over the budget", "not tried", tuple(f.params))
                    continue
                run = K.check(f, self.lang, Context(self, group), face=True)
                self.runs[g], self.own[g] = run, run.steps
                self.faces[g] = combine(g, run, tuple(f.params))
                if self.faces[g].status != "not tried" and self.below(group) + sum(self.own.get(x, 0) for x in group) > K.TREE:
                    self.faces[g] = unknown(g, "its interface tree is over the budget", "not tried", tuple(f.params))
            for g in group:
                self.groups[g] = group
        return self.faces[fn]

    def below(self, group):
        """The work of the interfaces that a group of units rests on: the nodes run for every unit that it reaches,
        each counted once. It depends on the units alone, never on what was worked out before, so an interface is
        the same whoever asks first. The walk stops as soon as the sum is over the budget."""
        seen, todo, total = set(group), [c for g in group for c in self.edges(g)], 0
        while todo and total <= K.TREE:
            c = todo.pop()
            if c in seen:
                continue
            seen.add(c)
            total += self.own.get(c, 0)
            todo += self.edges(c)
        return total

    def context(self, fn=None):
        """What a check of fn may take from the units that it calls."""
        if fn and self.charges:
            self.interface(fn)                     # so that its cycle of calls is known: the requirements are settled by cycle
        mine = fn if fn and self.charges and self.tree(fn) is not None else None      # a function that is no unit of the project
        return Context(self, self.groups.get(fn, frozenset({fn}) if fn else frozenset()), mine)      # (a nested one) is checked as before

    # ---- what a unit asks of its callers (the border, below)
    def requirements(self, fn, run=None):
        """{key: Req}: the conditions on its arguments that fn moves to its callers, each the precondition of a site
        of fn that is `moved` in fn's own check. None: not settled, and then fn moves nothing.

        They are worked out by the same check and the same plan as fn's own results (prove.Planner), so the two
        agree; a moved result whose requirement is not here is taken back (Planner.plan). The units below come
        first. In a cycle of calls the calls inside the cycle are charged too: the requirements of the cycle's units
        are worked out again, each round with those of the round before at the calls inside, until a round changes
        nothing. Every hop through a caller counts, and past CHAIN hops a requirement is not moved on, so
        the rounds end; if they do not settle within CHAIN + 2, the cycle moves nothing.
        run: a check of fn that was made already, with nothing extra, for a unit outside every cycle: it is the
        check that would be made here, so it is not made again."""
        if fn in self.reqs:
            return self.reqs[fn]
        if not self.charges or self.tree(fn) is None or self.interface(fn).status == "not tried":
            self.reqs[fn] = None
            return None
        group = self.groups.get(fn, frozenset({fn}))
        for g in group:
            self.reqs[g] = {}
        try:
            if not any(c in group for g in group for c in self.edges(g)):
                self.reqs[fn] = self.asks(fn, group, run if run is not None and not run.extra and run.f is self.tree(fn) else None)
            else:
                for _ in range(CHAIN + 2):
                    new = {g: self.asks(g, group) for g in sorted(group)}
                    same = all({k: q.depth for k, q in new[g].items()} == {k: q.depth for k, q in self.reqs[g].items()} for g in group)
                    self.reqs.update(new)
                    if same:
                        break
                else:
                    self.unsettled(group)
        except BaseException:
            for g in group:
                self.reqs.pop(g, None)
            raise
        return self.reqs[fn]

    def unsettled(self, group):
        for g in group:
            self.reqs[g] = None

    def asks(self, fn, group, run=None):
        """One round: the requirements of fn's moved sites, with what self.reqs holds for the units that it calls."""
        from . import prove as P
        f, out = self.tree(fn), {}
        if f is None:
            return out
        old, Meter.left = Meter.left, 10 ** 9          # as a check of its own would find it
        try:
            face = self.runs.get(fn)                   # the run for its interface: the same check where there is no loop, but
            if run is None and face is not None and not face.loops and not getattr(face, "too_large", False) \
                    and not any(site.stuck for site in face.sites.values()) and not self.movable(face) \
                    and all(self.demands(c) is None for c in sorted(self.edges(fn))):      # for a key of a parameter's map, which is stuck there
                return out                             # nothing to move, and nothing that it calls asks anything
            if run is None:
                run = K.check(f, self.lang, Context(self, group, fn, True))
            planner = P.Planner(run)
            planner.allowed = None                     # what is moved here IS what the interface states
            for key in self.movable(run, planner):
                r = planner.plan(run.sites[key])
                for q in r.requires if r.status == "moved" else ():
                    if q.key() not in out or q.depth < out[q.key()].depth:
                        out[q.key()] = q
        finally:
            Meter.left = old
        return out

    def movable(self, run, planner=None):
        """The sites of a run that can come out as moved: one of their goals speaks of nothing but the arguments, or
        holds only under a requirement. The others are proved or unknown whatever a proof search finds, and are not
        searched for here."""
        from . import prove as P
        planner = planner or P.Planner(run)
        out = []
        for key in sorted(run.sites, key=repr):
            site = run.sites[key]
            if not site.stuck and any(g.needs or g.hop <= CHAIN and planner.move(g) is not None for g in site.goals):
                out.append(key)
        return out

    def demands(self, fn):
        """What every call of fn is charged with (Demands), or None if that is nothing."""
        f = self.tree(fn)
        if f is None or not self.charges:
            return None
        reqs = self.requirements(fn) or {}
        claims = getattr(f.claims, "params", None) or {}
        types = {n: c for n, c in claims.items() if c[0].known() and {x for x, _ in c[1]} <= {"declared", "stub"}}
        return Demands(tuple(f.params), types, tuple(reqs[k] for k in sorted(reqs))) if types or reqs else None

    def contract(self, fn):
        """The hash of all that a caller's check takes from fn: its interface (the result), what it asks of its
        callers, and the declared types that they are held to. A caller is worked out again when this changes."""
        d, reqs = self.demands(fn), self.requirements(fn) if self.charges else {}
        return digest("contract", [self.interface(fn).digest(), None if reqs is None else sorted(reqs),
                                   sorted((n, repr(c[0])) for n, c in d.types.items()) if d else []])


class Context:
    """The interfaces that one check may use. A call inside the same cycle is not tried."""

    def __init__(self, project, group, unit=None, computing=False):
        self.project, self.group, self.used = project, group, {}
        self.unit, self.computing = unit, computing      # computing: for the requirements
        self.charges = project.charges and unit is not None      # a run for an interface charges nothing: it asks for no results
        self.asked = {}

    def demands(self, fn):
        """What a call of fn is charged with. Asking is using: the caller's key holds the callee's contract."""
        if fn not in self.asked:
            self.asked[fn] = self.project.demands(fn)
            if not self.computing:
                self.used[fn] = self.project.contract(fn)
        return self.asked[fn]

    def binding(self, call):
        """{parameter: the index of the call's read that it gets, or ("const", its default)} for a Call node of
        this unit's tree, or None where the adapter cannot tell."""
        return self.project.adapter.binding(self.unit, call)

    def allowed(self, run=None):
        """The requirements that the unit's own interface states: only these may be moved. run: the check that asks."""
        return set(self.project.requirements(self.unit, run) or ()) if self.unit else set()

    def result(self, fn):
        if fn in self.group:
            face = unknown(fn, "a call inside its own cycle of calls", "not tried")
        else:
            face = self.project.interface(fn)
        self.used[fn] = face.digest()
        return face


def gateway(exports, top, open_names):
    """The hash of a module as other modules see it. exports: {name: interface hash} of what they use; top: the hash of
    top-level code that does more than define names (or None); open_names: names that something may rebind."""
    return digest("gateway", [sorted(exports.items()), top, sorted(open_names)])


# ======== the border between a function and the code that calls it (DESIGN.md section 11.6)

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
