"""From the goals of check.py to AnTT, and back with a result for each obligation.

A theorem is named by the hash of its own text. An obligation is `proved` only if AnTT's kernel has admitted the
theorem of every path that reaches it, and of every loop fact that those rest on. The helper in linear.py chooses what
to try; its opinion never becomes a result.

  proved    AnTT accepted it. `assumptions` says what it rests on; empty: on nothing but the trusted parts
  moved     it follows from a condition on the arguments, given as a precondition. AnTT accepted that it does, and
            that the condition has an example. The function itself does not show that the condition holds
  refuted   an input of the declared types breaks it, and was run (the adapter's work: refute)
  unknown   none of these, with a reason: it was tried, and failed
  not tried no proof was attempted: AnTT was not run, or the function was over the checker's budget
  none      there is no obligation, e.g. because the operation formats a text
"""
import hashlib
import itertools
import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from . import project as boundary
from .check import WEIGHT, check, weight
from .linear import never, Lin, atoms, clash, core, corners, facts, follows, inside, lin, negate

HEADER = """-- Written by shared/prove.py. Every theorem is one obligation on one path, or a fact that one rests on.
from Prim.Native.Nat use ℕ
from RattleIntegers.Integer use negsuc, pos, ℤ, ◌*ℤ◌, ◌+ℤ◌, ◌<ℤ◌, ◌≤ℤ◌
from pyport.Eval use int_and, quotient, remainder
from pyport.Floor use and-mask, corner-hh, corner-hl, corner-lh, corner-ll, floors, quotient-within, remainder-positive
from std.Path use ◌≡◌
"""


# ---- text
class Text:
    """Names for the unknowns in the order in which they turn up, so that equal goals have equal text."""

    def __init__(self):
        self.names, self.props, self.lemmas, self.products = {}, {}, {}, {}

    def number(self, n):
        return f"pos {n}" if n >= 0 else f"negsuc {-n - 1}"

    def atom(self, a):
        if a[0] in ("n", "z"):
            x = self.names.setdefault(a, f"{'n' if a[0] == 'n' else 'x'}{len(self.names) + 1}")
            return f"pos {x}" if a[0] == "n" else x
        p, q = self.term(a[1]), self.term(a[2])
        if a[0] == "rem" and a[2].parts:
            self.lemmas[f"remainder-positive ({p}) ({q}) (omega floors)"] = a
        if a[0] == "and":
            self.lemmas[f"and-mask ({p}) {a[2].const}"] = a
        if a[0] == "mul" or a[0] == "quot" and a[2].parts:
            self.products[a] = p, q                            # the inner ones come first: their terms were written first
        return f"({p}) *ℤ ({q})" if a[0] == "mul" else f"{ {'quot': 'quotient', 'rem': 'remainder', 'and': 'int_and'}[a[0]]} ({p}) ({q})"

    def term(self, t):
        out = []
        for a, k in t.parts:
            x = self.atom(a)
            out.append(x if k == 1 else f"({self.number(k)}) *ℤ ({x})")
        if t.const or not out:
            out.append(self.number(t.const))
        return " +ℤ ".join(x if len(out) == 1 else f"({x})" for x in out)

    def formula(self, f):
        if f[0] == "prop":
            return self.props.setdefault(f, f"P{len(self.props) + 1}")
        t = f[1]
        left = self.term(Lin(max(t.const, 0), {a: k for a, k in t.parts if k > 0}))
        right = self.term(Lin(max(-t.const, 0), {a: -k for a, k in t.parts if k < 0}))
        return f"({left}) ≤ℤ ({right})" if f[0] == "le" else f"({left}) ≡ ({right})" + (" → ⊥" if f[0] == "ne" else "")

    def binders(self):
        return " ".join([f"({n} : {'ℕ' if a[0] == 'n' else 'ℤ'})" for a, n in self.names.items()] + [f"({p} : Type 0)" for p in self.props.values()])

    def rules(self, hyps, goals, masks):
        """The lemmas about products and quotients, as far as the hypotheses bound what stands in them."""
        cons = [f[1] for f in hyps if f[0] in ("le", "eq")] + [-f[1] for f in hyps if f[0] == "eq"]
        cons += facts(sorted(set().union(*(atoms(f) for f in (*hyps, *goals))), key=repr))
        out, of = [], {}                                       # of: atom -> its rules
        for rule, a, u, v in corners(list(self.products), cons):
            p, q = self.products[a]
            inner = [x for b in inside(set().union(a[1].atoms(), a[2].atoms())) for x in of.get(b, ())]      # a product in a product
            known = f"(omega ({', '.join(['floors', *masks, *inner])}))" if inner or masks else "(omega floors)"
            bounds = "" if u is None else f" ({self.number(u)}) ({self.number(v)})"
            out.append(f"{rule} ({p}) ({q}){bounds} {known} {known}")
            of.setdefault(a, []).append(out[-1])
        return out

    def proof(self, hyps, goals):
        """The lemmas of a remainder by an unknown need its divisor to be positive: only where that follows."""
        good = [text for text, a in self.lemmas.items()
                if a[0] == "and" or clash([*hyps, *negate(("le", -a[2] + 1))])]
        masks = [text for text, a in self.lemmas.items() if a[0] == "and"]
        good += self.rules(hyps, goals, masks)
        if masks:                                    # that the divisor is positive may itself rest on a mask's bounds
            good = [text.replace("(omega floors)", f"(omega ({', '.join(['floors', *masks])}))") for text in good]
        return f"omega ({', '.join(['floors', *good])})" if good else "omega floors"


def theorem(hyps, goals):
    """(name, text): the hypotheses give all the goals."""
    t = Text()
    hs = [t.formula(h) for h in hyps]
    gs = [t.formula(g) for g in goals]
    goal = gs[0] if len(gs) == 1 else " × ".join(f"({g})" for g in gs)
    proof = t.proof(hyps, goals)
    if goals[0][0] == "prop":
        proof = f"h{hyps.index(goals[0]) + 1}"
    arrows = " → ".join(([t.binders()] if t.binders() else []) + [f"({h})" for h in hs] + [goal])
    head = " ".join([*t.names.values(), *t.props.values(), *(f"h{i + 1}" for i in range(len(hs)))])
    return named(arrows, head, proof)


def named(statement, head, proof):
    name = "g" + hashlib.sha256(f"{statement}\n{head} = {proof}".encode()).hexdigest()[:20]
    return name, f"pub {name} : {statement}\n{name}{' ' * bool(head)}{head} = {proof}\n"


def moving(hyps, goals, example):
    """(name, text): with the precondition `hyps -> goals` on the arguments the goal holds; and the example fits."""
    t = Text()
    hs = [t.formula(h) for h in hyps]
    gs = " × ".join(f"({t.formula(g)})" for g in goals)
    pre = " → ".join([f"({h})" for h in hs] + [f"({gs})"])
    names = " ".join([*t.names.values(), "pre", *(f"h{i + 1}" for i in range(len(hs)))])
    one = named(" → ".join([t.binders(), f"({pre})", *(f"({h})" for h in hs), gs]), names,
                " ".join(["pre", *(f"h{i + 1}" for i in range(len(hs)))]))
    closed = [(k, u.put({a: lin(v) for a, v in example.items()})) for k, u in (*hyps, *goals)]
    return one, theorem([], closed)


def words(run, f):
    """A formula for people."""
    t = f[1]

    def inner(t):
        return term(t) if len(t.parts) + bool(t.const) < 2 and (t.const >= 0 and all(k == 1 for _, k in t.parts)) else f"({term(t)})"

    def term(t):
        out = ""
        for a, k in sorted(t.parts, key=lambda x: x[1] < 0):
            x = run.info[a][1] if a in run.info else {"quot": "({} // {})", "rem": "({} % {})", "and": "({} & {})", "mul": "({} * {})"}[a[0]].format(*map(inner, a[1:]))
            x = x if abs(k) == 1 else f"{abs(k)} * {x}"
            out += (" - " if k < 0 else " + ") + x if out else ("-" if k < 0 else "") + x
        return (out + (f" {'-' if t.const < 0 else '+'} {abs(t.const)}" if t.const else "")) if out else str(t.const)
    left = term(Lin(max(t.const, 0), {a: k for a, k in t.parts if k > 0}))
    right = term(Lin(max(-t.const, 0), {a: -k for a, k in t.parts if k < 0}))
    return f"{left} {'<=' if f[0] == 'le' else '==' if f[0] == 'eq' else '!='} {right}"


# ---- which hypotheses, and what they rest on
@dataclass
class Result:
    kind: str
    at: tuple
    status: str
    reason: str = ""
    assumptions: tuple = ()             # of (class, text)
    theorems: tuple = ()                # the names of all that AnTT must accept for this
    preconditions: tuple = ()
    example: str = ""
    trivial: bool = False               # settled by the operation's own constants
    repeat: bool = False                # the same obligation has been met before on every path
    attempts: tuple = ()                # of (method, microseconds, did it work): measured, never estimated. "search" is the
                                        # helper's, which settles nothing; the others are AnTT's, summed over the theorems
    settled: str = ""                   # the step of demand.py that settled it: trivial, omega, template, borrowed, suggestion
    facts: tuple = ()                   # the loop facts that the proof rests on, as check.py's keys
    requires: tuple = ()                # of a moved one: the requirements on the callers (boundary.Req) that it holds under
    about: tuple = ()                   # of a site at a call or a return: what is asked there (check.Site.about)
    known: tuple = ()                   # of a type's conditions that were not shown: how far from each one can come, None for no end
    rests: tuple = ()                   # the declarations of parameters and of results of calls that the proof rests on,
                                        # by where they stand (boundary.rests): what boundary.Ledger may find checked

    def record(self, texts):
        """What a lock file keeps. `proof` is the hash of all the theorems' texts, statements and proofs."""
        out = {"kind": self.kind, "result": self.status, "assumes": [list(x) for x in self.assumptions], "proof": None}
        if self.theorems:
            out["proof"] = hashlib.sha256("\n".join(texts[n] for n in self.theorems).encode()).hexdigest()
        if self.preconditions:
            out["preconditions"] = list(self.preconditions)
        if self.example:
            out["example"] = self.example
        if self.status == "unknown":
            out["reason"] = self.reason
        if self.attempts:
            out["attempts"] = [list(x) for x in self.attempts]
        if self.known:
            out["known"] = list(self.known)
        if self.status == "not tried":
            out["reason"] = self.reason
        if self.settled:
            out["settled"] = self.settled
        if self.about:
            out["about"] = list(self.about[:1]) + [str(x) for x in self.about[1:]]
        return out


def agree(tags):
    """Can these assumptions about the kinds of one value hold together?"""
    kinds = {}
    for t in tags:
        if t.kinds:
            kinds[t.of] = kinds.get(t.of, set(t.kinds)) & set(t.kinds)
    return all(kinds.values())


def proof(run, goal):
    """(hypotheses, tags, loop facts used) for all the goal's formulas, or None."""
    used = []
    for f in goal.formulas:
        got = core(goal.hyps, f, weight)
        if got is None and getattr(run, "refined", False):
            got = never(goal.hyps, weight)
        if got is None:
            return None
        used += [h for h in got if h not in used]
    tags = set(goal.tags)
    for f in [*goal.formulas, *(h[0] for h in used)]:
        for a in atoms(f):
            if a in run.info:
                tags |= goal.typed.get(a, run.info[a][0])
    for h in used:
        tags |= h[1]
    return used, tags, {h[2] for h in used if isinstance(h[2], tuple)}


LATER = object()


def short_of(hyps, f, most=2 ** 53):
    """The least k for which t <= k is shown, where t <= 0 was asked: 0 if it holds, None if there is no end below `most`. Only told to people."""
    holds_at = lambda k: follows(hyps, ("le", f[1] - k)) or never(hyps, weight) is not None
    if f[0] != "le" or holds_at(0):
        return 0 if f[0] == "le" else None
    if not holds_at(most):
        return None
    low, high = 0, 1
    while not holds_at(high):
        low, high = high, high * 8
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if holds_at(mid) else (mid, high)
    return high


class Planner:
    """Turns the sites of one function into theorems, and the theorems' verdicts into results."""

    def __init__(self, run):
        self.run, self.texts, self.facts = run, {}, {}
        self.allowed = LATER                     # in a project that charges its call sites, a condition is moved only if
                                                 # the interface states it: asked for when the first one is moved
        self.made, self.seen = {}, set()         # theorem -> (the goal's formulas, the hypotheses used); loop facts met

    def put(self, named_text):
        self.texts[named_text[0]] = named_text[1]
        return named_text[0]

    def fact(self, key):
        """(theorems, tags, other loop facts) that a loop fact rests on, or None."""
        if key not in self.facts:
            names, tags, uses = set(), set(), set()
            self.facts[key] = names, tags, uses
            for g in self.run.invs.get(key, [None]):
                got = proof(self.run, g) if g else None
                if got is None:
                    self.facts[key] = None
                    break
                names.add(self.put(theorem([h[0] for h in got[0]], list(g.formulas))))
                tags |= got[1]
                uses |= got[2]
        return self.facts[key]

    def closed(self, names, tags, uses):
        """With all the loop facts below. The facts of one loop may rest on each other: that is the induction."""
        todo, seen = list(uses), set()
        while todo:
            k = todo.pop()
            if k in seen:
                continue
            seen.add(k)
            got = self.fact(k)
            if got is None:
                return None
            self.seen.add(k)
            names |= got[0]
            tags |= got[1]
            todo += got[2]
        return names, tags

    def prove(self, goal):
        got = proof(self.run, goal)
        if got is None:
            return None
        name = self.put(theorem([h[0] for h in got[0]], list(goal.formulas)))
        self.made[name] = goal.formulas, [h[0] for h in got[0]]
        whole = self.closed({name}, set(got[1]), got[2])
        if whole is None or not agree(whole[1]):
            return None
        if any(t.kinds for t in whole[1]) and got[0] and clash([h[0] for h in got[0] if h[0][0] != "prop"]):
            return None                                       # proved only because the assumptions cannot hold here
        return *whole, got[0]

    moving = "index"         # the kind of the obligation that plan() is moving: the requirement names it

    def move(self, goal):
        """(theorems, tags, precondition, example, requirement) if the goal speaks of nothing but the arguments."""
        kind = self.moving
        run, env, tags = self.run, {}, set(goal.tags)
        if goal.formulas[0][0] == "prop":
            return None
        for f, ts, origin in goal.hyps:
            if origin == "link":
                new = max((a for a, k in f[1].parts if a in run.info and run.info[a][2] is not None and abs(k) == 1), key=lambda a: a[1], default=None)
                if new:
                    env[new] = run.info[new][2], ts

        def back(t, depth=0):
            found = [a for a in t.atoms() if a in env and a not in run.entry]
            if not found or depth > 12:
                return t
            for a in found:
                tags.update(env[a][1])
            return back(t.put({a: env[a][0] for a in found}), depth + 1)
        goals = [(k, back(t)) for k, t in goal.formulas]
        mine = lambda f: all(a in run.entry or a[0] not in ("n", "z") for a in atoms(f))
        if not all(map(mine, goals)) or not any(atoms(g) for g in goals):
            return None
        hyps, seen = [], set().union(*(atoms(g) for g in goals))
        for f, ts, origin in goal.hyps:
            if f[0] == "prop" or origin == "link" or isinstance(origin, tuple):
                continue
            g = (f[0], f[1].put({a: env[a][0] for a in f[1].atoms() if a in env and a not in run.entry and env[a][1] <= tags}))
            if mine(g) and atoms(g) and atoms(g) <= seen and g not in hyps:
                hyps.append(g)
                tags |= ts
        for f in [*goals, *hyps]:
            for a in atoms(f):
                if a in run.info:
                    tags |= goal.typed.get(a, run.info[a][0])
        if not agree(tags):
            return None
        free = sorted({a for f in [*goals, *hyps] for a in atoms(f) if a[0] in ("n", "z")})
        if len(free) > 4:
            return None
        tries = {"n": (1, 0, 2, 3, 4, 8, 16), "z": (1, 0, -1, 2, 3, 5, 8)}
        for vals in itertools.product(*(tries[a[0]] for a in free)):
            example = dict(zip(free, vals))
            if all(holds(f, example) for f in [*hyps, *goals]):
                one, two = moving(hyps, goals, example)
                plain = lambda f: f[0] == "le" and f[1].const <= 0 and all(a[0] == "n" and k < 0 for a, k in f[1].parts)      # always true
                when, then = [h for h in hyps if not plain(h)], [g for g in goals if not plain(g)] or goals
                said = (f"if {' and '.join(words(run, h) for h in when)}: " if when else "") + " and ".join(words(run, g) for g in then)
                return {self.put(one), self.put(two)}, tags, said, ", ".join(f"{run.info[a][1]} = {v}" for a, v in example.items()), \
                    boundary.requirement(run, kind, hyps, goals, said, goal.hop)
        return None

    def plan(self, site):
        """What would be the result if AnTT accepted everything."""
        res = self.planned(site)
        if site.kind == "type" and res.status in ("unknown", "moved") and getattr(self.run, "refined", False) and 0 < len(site.goals) <= 12:
            res.known = tuple(max(got, key=lambda x: (x is None, x or 0)) for got in zip(*([short_of(g.hyps, f) for f in g.formulas] for g in site.goals)))
        return res

    def planned(self, site):
        names, tags, pre, example, reqs = set(), set(), [], "", []
        res = Result(site.kind, site.at, "unknown", about=site.about)
        for t in site.void:
            tags |= t
        if site.stuck:
            res.reason = site.stuck[0]
            return res
        if not site.goals:
            res.status, res.reason = ("none", "no obligation") if site.void else ("unknown", "no path reaches it")
            res.assumptions, res.rests = said(tags), boundary.rests(tags) if site.void else ()
            return res
        trivial = repeat = True
        self.seen = set()
        for g in site.goals:
            got = self.prove(g)
            if got and g.needs:                  # it holds only if the callers give what the goal names
                names |= got[0]
                tags |= got[1]
                trivial = repeat = False
                pre += [q.text for q in g.needs]
                reqs += g.needs
                continue
            if got:
                names |= got[0]
                tags |= got[1]
                trivial &= not any(atoms(f) for f in g.formulas)
                met = {h[0] for h in g.hyps if h[2] == "after"}                  # whichever proof was found
                rest = [f for f in g.formulas if not follows([], f)]            # without what any numbers meet: 0 <= a length
                repeat &= bool(rest) and met.issuperset(rest)
                continue
            trivial = repeat = False
            self.moving = site.about[4] if site.kind == "requires" else site.kind
            got = self.move(g) if g.hop <= boundary.CHAIN else None
            if got is None:
                res.reason = self.why(g) if g.hop <= boundary.CHAIN else f"a requirement that has been moved through {boundary.CHAIN} callers already"
                if res.reason.startswith(NOT_TRIED):
                    res.status = "not tried"
                return res
            names |= got[0]
            tags |= got[1]
            pre.append(got[2])
            example = got[3]
            reqs.append(got[4])
        if not agree(tags):
            res.reason = "only under assumptions that contradict each other"
            return res
        res.status = "moved" if pre else "proved"
        res.assumptions, res.theorems, res.preconditions = said(tags), tuple(sorted(names)), tuple(dict.fromkeys(pre))
        res.example, res.trivial, res.repeat = example, trivial, repeat and not trivial
        res.facts = tuple(sorted(self.seen))
        res.rests = boundary.rests(tags)
        if pre and self.allowed is LATER:
            ctx = self.run.context
            self.allowed = ctx.allowed(self.run) if boundary.charges(self.run) and not ctx.computing else None
        if pre and self.allowed is not None and not all(q is not None and q.key() in self.allowed for q in reqs):
            # the callers are charged with what the interface states, and with nothing else: so this is not moved
            res.status, res.reason = "unknown", "a condition on the arguments that the interface of the unit does not state"
            res.assumptions, res.theorems, res.preconditions, res.example, res.trivial, res.repeat, res.rests = (), (), (), "", False, False, ()
            return res
        res.requires = tuple(q for q in reqs if q is not None)
        return res

    def why(self, goal):
        """The kind of fact that is missing: where the unknowns of the goal come from."""
        srcs = [self.run.info[a][1] for f in goal.formulas for a in sorted(atoms(f), key=repr) if a in self.run.info]
        late = next((s for s in srcs if "whose interface was not tried (" in s), None)
        if late:
            return f"{NOT_TRIED}: {late.partition('whose interface was not tried (')[2].partition(')')[0]}"
        for words_, reason in REASONS:
            if any(any(w in s for w in words_) for s in srcs):
                return reason
        if goal.formulas[0][0] != "prop" and not any(atoms(f) for f in goal.formulas):
            return "fails by its constants, if the path is ever taken"
        return "nothing is known of an argument or its length, and the condition could not be moved"


NOT_TRIED = "the interface of a call was not tried"
REASONS = (
    (("unknown call may change",), "a length that an unknown call may change"),
    (("which a loop changes", "a loop sets", "a loop's counter"), "a number or length that a loop changes"),
    (("an error may have",), "a value after an error was caught"),
    (("the result of",), "the result of a call"),
    (("an item of", "slice of"), "an item or slice of a container"),
    (("differs between", "does not set"), "a value that differs between paths"),
    (("nested function rebinds",), "a name that a nested function rebinds"),
    (("after a",), "a length after a store"),
    ((".",), "an attribute or its length"),
)


def holds(f, env):
    def val(t):
        return t.const + sum(k * at(a) for a, k in t.parts)

    def at(a):
        if a in env:
            return env[a]
        p, q = val(a[1]), val(a[2])
        return p * q if a[0] == "mul" else p & q if a[0] == "and" else p // q if a[0] == "quot" else p % q
    try:
        v = val(f[1])
    except ZeroDivisionError:
        return False
    return v <= 0 if f[0] == "le" else v == 0 if f[0] == "eq" else v != 0


def said(tags):
    return tuple(sorted({(t.cls, t.text) for t in tags}))


# ---- AnTT
class Antt:
    """Runs the checker on generated modules, in a project of their own."""

    def __init__(self, folder, home, antt=None, low=()):
        """folder: where the modules go. home: this repository."""
        self.folder, self.low = folder, list(low)
        rattle = os.path.join(home, "..", "..", "rattle")       # beside this repository
        self.antt = antt or os.environ.get("ANTT") or os.path.join(rattle, "rattle", "build", "cargo-mac", "release", "antt")
        self.env = {**os.environ, "ANTT_CACHE_DIR": os.environ.get("ANTT_CACHE_DIR") or os.path.join(home, "scratch", "antt-cache")}
        os.makedirs(os.path.join(folder, "src"), exist_ok=True)
        rel = lambda *p: os.path.relpath(os.path.join(*p), folder)
        with open(os.path.join(folder, "antt-project.json"), "w", encoding="utf-8") as f:
            json.dump({"name": "obligations", "mounts": {
                "std": rel(rattle, "antt", "lib"), "native": rel(rattle, "antt", "lib", "native"),
                "RattleIntegers": rel(rattle, "rattle", "logic", "semantics", "integers"), "pyport": rel(home, "antt")},
                "native-extensions": ["nat"]}, f)

    def accepted(self, module, texts, limit=None):
        """{name: microseconds} of the theorems that the kernel has admitted, of {name: text}. self.times has all.
        limit: seconds; if the checker takes longer, nothing is accepted and self.late is set."""
        self.times, self.late = {}, False
        if not texts:
            return {}
        body = HEADER + "".join(f"\n{texts[n]}" for n in sorted(texts))
        path = os.path.join(self.folder, "src", module + ".antt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        with open(os.path.join(self.folder, "src", "Lib.antt"), "w", encoding="utf-8") as f:
            f.write(f"pub mod {module}\n")
        try:
            p = subprocess.run([*self.low, self.antt, "report", "--no-advice", path], capture_output=True, env=self.env, timeout=limit)
        except subprocess.TimeoutExpired:
            self.late = True
            return {}
        try:
            report = json.loads(p.stdout)
        except ValueError:
            raise RuntimeError(f"antt gave no report: {p.stderr.decode()[:500]}") from None
        self.build = report["antt"]["kernel_build"]
        for d in report["declarations"]:
            if d["name"] in texts:
                c = d["counters"]
                self.times[d["name"]] = c["elab_micros"] + c["kernel_micros"]
        return {d["name"]: self.times[d["name"]] for d in report["declarations"] if d["name"] in texts and admitted(d)}


def admitted(d):
    """Nothing but the kernel's own yes counts."""
    return d.get("kernel_checked") is True and d.get("assumed") is False and d.get("verdict", "admitted") == "admitted" \
        and not (d.get("errors") or d.get("goals") or d.get("depends_on_holes") or d.get("depends_on_unadmitted"))


def results(f, language, antt, module, context=None):
    """The results of one function's obligations, {(kind, place): Result}, and what was run."""
    run = check(f, language, context)
    planner = Planner(run)
    plans = {}
    for key, site in run.sites.items():
        t = time.perf_counter_ns()
        r = plans[key] = planner.plan(site)
        if site.goals and not site.stuck:
            r.attempts = (("search", (time.perf_counter_ns() - t) // 1000, bool(r.theorems)),)
    need = set().union(*(r.theorems for r in plans.values())) if plans else set()
    yes = antt.accepted(module, {n: planner.texts[n] for n in need}) if antt else {}
    for r in plans.values():
        if r.theorems and antt:
            method = "constants" if r.trivial else "omega" if any("omega" in planner.texts[n] for n in r.theorems) else "hypothesis"
            r.attempts += ((method, sum(antt.times.get(n, 0) for n in r.theorems), set(r.theorems) <= set(yes)),)
        if r.status in ("proved", "moved") and not set(r.theorems) <= set(yes):
            r.status, r.reason = ("unknown", "AnTT did not accept a proof that the helper expected") if antt else ("not tried", "not checked by AnTT")
            r.trivial = r.repeat = False
    return plans, run, planner, yes
