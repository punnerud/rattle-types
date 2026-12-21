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
"""
import hashlib
import json
from dataclasses import dataclass, field
from . import boundary as B, check as K, tree as T
from .linear import Meter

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
        self.reqs = {}                             # unit -> {key: boundary.Req} that it asks of its callers; None: not settled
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

    # ---- what a unit asks of its callers (boundary.py)
    def requirements(self, fn, run=None):
        """{key: Req}: the conditions on its arguments that fn moves to its callers, each the precondition of a site
        of fn that is `moved` in fn's own check. None: not settled, and then fn moves nothing.

        They are worked out by the same check and the same plan as fn's own results (prove.Planner), so the two
        agree; a moved result whose requirement is not here is taken back (Planner.plan). The units below come
        first. In a cycle of calls the calls inside the cycle are charged too: the requirements of the cycle's units
        are worked out again, each round with those of the round before at the calls inside, until a round changes
        nothing. Every hop through a caller counts, and past boundary.CHAIN hops a requirement is not moved on, so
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
                for _ in range(B.CHAIN + 2):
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
            if not site.stuck and any(g.needs or g.hop <= B.CHAIN and planner.move(g) is not None for g in site.goals):
                out.append(key)
        return out

    def demands(self, fn):
        """What every call of fn is charged with (boundary.Demands), or None if that is nothing."""
        f = self.tree(fn)
        if f is None or not self.charges:
            return None
        reqs = self.requirements(fn) or {}
        claims = getattr(f.claims, "params", None) or {}
        types = {n: c for n, c in claims.items() if c[0].known() and {x for x, _ in c[1]} <= {"declared", "stub"}}
        return B.Demands(tuple(f.params), types, tuple(reqs[k] for k in sorted(reqs))) if types or reqs else None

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
