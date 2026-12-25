"""Proofs on demand: the cheapest method first, each step with a limit, and the step that settled it recorded.

    trivial      the goal has no unknowns: AnTT computes it
    omega        the helper picks hypotheses (and loop facts of the simple shapes), AnTT's omega proves the theorem
    template     the function is checked once more with the loop templates (templates.py) as further candidates
    borrowed     a goal that still has no proof is given the hypotheses of an accepted goal of the same shape
                 (borrow.py), and loops are offered the facts of similar functions
    suggestion   candidates read from a file, written by a person or a model at another time (`suggest`): loop facts,
                 which are proved like any other, and types, which are assumptions of the class `suggested`

Every step ends in AnTT, and only its yes counts. A later step runs only for a function that still has an unknown
obligation, so most functions pay for the first two alone. The limits: the checker's own budgets, which count work
and not seconds (check.py), a number of hypotheses tried for a borrowed proof, and seconds for each run of AnTT. A
result past a limit is `not tried`, never `unknown`: unknown means that the steps ran and failed.

Nothing here calls a model or a network service. DESIGN.md sections 11.2 and 11.5.
"""
import dataclasses
import json
import os
import time
from . import check as K, prove as P
from .linear import atoms
from .types import Ty

SECONDS = 120                # for one run of AnTT
STEPS = ("trivial", "omega", "template", "borrowed", "suggestion")
OFF = set()                  # steps switched off, for measuring: template, borrowed, suggestion


def missing(run):
    """(status, reason) of a site that the checker gives no result for."""
    if getattr(run, "too_large", False):
        return "not tried", "over the checker's budget"
    return "unknown", "the checker gives no result for it"


def suggest(obligation, path=None):
    """Candidates for one unknown obligation: [{"kind": "invariant", "loop": line, "text": ..} |
    {"kind": "type", "param": name, "type": {..}} | {"kind": "lemma", ..}], read from a JSON file
    {unit: [candidate, ..]} (scratch/c/suggestions.json, or $SUGGESTIONS). The file is written at another time, by a
    person or a model; this function calls nothing. A candidate counts only once it is checked: demand.results.
    obligation: {"unit": .., "line": .., "kind": ..}; a candidate with a "line" is for that obligation only."""
    path = path or os.environ.get("SUGGESTIONS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scratch", "c", "suggestions.json")
    if path not in suggest.files:
        try:
            with open(path, encoding="utf-8") as f:
                suggest.files[path] = json.load(f)
        except (OSError, ValueError):
            suggest.files[path] = {}
    return [c for c in suggest.files[path].get(obligation["unit"], ()) if c.get("line") in (None, obligation.get("line"))]


suggest.files = {}


def ty(spec):
    """A suggested type, from JSON: {"kind": .., "opt": .., "item": {..}, "items": [..]}."""
    if not isinstance(spec, dict) or spec.get("kind") not in ("int", "bool", "float", "none", "text", "bytes", "tuple", "list", "map", "set"):
        return None
    items = [ty(x) for x in spec["items"]] if isinstance(spec.get("items"), list) else None
    item = ty(spec["item"]) if spec.get("item") else None
    return Ty(spec["kind"], bool(spec.get("opt")), tuple(items) if items is not None and None not in items else None, item)


class Suggested:
    """A function's declarations, with suggested types for some parameters. A suggested type is an assumption."""

    def __init__(self, claims, types):
        self.claims = claims
        self.params = {**(claims.params if claims is not None else {}), **types}

    def member(self, cls, name):
        return self.claims.member(cls, name) if self.claims is not None else None


def accepted(antt, module, texts, limit):
    """AnTT's yes for each theorem, within the limit: ({name: microseconds}, was it in time)."""
    if not texts:
        return {}, True
    yes = antt.accepted(module, texts, limit)
    return yes, not getattr(antt, "late", False)


def settle(r, planner, antt, yes, in_time, step):
    """A planned result becomes a result: only with AnTT's yes for every theorem."""
    if r.theorems:
        method = "constants" if r.trivial else "omega" if any("omega" in planner.texts[n] for n in r.theorems) else "hypothesis"
        r.attempts += ((method if step in ("trivial", "omega") else step, sum(antt.times.get(n, 0) for n in r.theorems), set(r.theorems) <= set(yes)),)
    if r.status in ("proved", "moved"):
        if set(r.theorems) <= set(yes):
            r.settled = "trivial" if r.trivial and step == "omega" else step
        elif not in_time:
            r.status, r.reason = "not tried", f"AnTT was over the limit of {SECONDS} s for the step {step}"
            r.trivial = r.repeat = False
        else:
            r.status, r.reason = "unknown", "AnTT did not accept a proof that the helper expected"
            r.trivial = r.repeat = False
    return r


def open_sites(plans, run):
    """The sites that a later step may still settle: unknown, with a goal to prove."""
    return [k for k, r in plans.items() if r.status == "unknown" and run.sites[k].goals and not run.sites[k].stuck]


def results(f, language, antt, module, context=None, bank=None, unit=None, similar=None, suggestions=None, seconds=SECONDS):
    """The results of one function's obligations, {(kind, place): Result}, and what was run: as prove.results, with
    the later steps for what the first leave unknown. bank: borrow.Bank or None; similar: unit -> units whose loop
    facts to offer; suggestions: obligation -> candidates (`suggest`), or None."""
    run = K.check(f, language, context)
    planner = P.Planner(run)
    plans, used = {}, {}
    for key, site in run.sites.items():
        t = time.perf_counter_ns()
        r = plans[key] = planner.plan(site)
        if site.goals and not site.stuck:
            r.attempts = (("search", (time.perf_counter_ns() - t) // 1000, bool(r.theorems)),)
    if not antt:
        for r in plans.values():
            if r.status in ("proved", "moved"):
                r.status, r.reason, r.trivial, r.repeat = "not tried", "not checked by AnTT", False, False
        return plans, run, planner, {}
    need = set().union(*(r.theorems for r in plans.values())) if plans else set()
    yes, in_time = accepted(antt, module, {n: planner.texts[n] for n in need}, seconds)
    yes = dict(yes)
    for r in plans.values():
        settle(r, planner, antt, yes, in_time, "omega")
    learn(bank, unit, run, planner, plans, yes)

    def again(step, extra, f2=None, every=False):
        """Check once more with further candidates, and take every site that this settles and the step before did not.
        every: also the sites where no goal could be stated (a suggested type may give them one)."""
        todo = [k for k, r in plans.items() if r.status == "unknown"] if every else open_sites(plans, run)
        if not todo:
            return
        run2 = K.check(f2 or f, language, context, extra)
        if getattr(run2, "too_large", False) or getattr(run2, "simple", False) and not run.simple:
            for k in todo:
                plans[k].attempts += ((step, 0, False),)
            return
        p2 = P.Planner(run2)
        new = {k: p2.plan(run2.sites[k]) for k in todo if k in run2.sites}
        new = {k: r for k, r in new.items() if r.status in ("proved", "moved")}
        need = set().union(*(r.theorems for r in new.values())) if new else set()
        got, ok = accepted(antt, f"{module}{step.title()}", {n: p2.texts[n] for n in need}, seconds)
        for k in todo:
            r = new.get(k)
            if r is None:
                plans[k].attempts += ((step, 0, False),)
                continue
            r.attempts = plans[k].attempts
            origins = {run2.origins.get(x, "auto") for x in r.facts}
            label = "suggestion" if "suggested" in origins or step == "suggestion" else "borrowed" if "borrowed" in origins else "template" if "template" in origins else step
            settle(r, p2, antt, got, ok, label)
            if r.status in ("proved", "moved") or r.status == "not tried":
                plans[k], used[k] = r, (run2, p2)
                planner.texts.update({n: p2.texts[n] for n in r.theorems})
                yes.update({n: got[n] for n in r.theorems if n in got})
        learn(bank, unit, run2, p2, new, got)

    if "template" not in OFF and run.loops and not run.simple:
        again("template", {"templates": True})
    if bank is not None and "borrowed" not in OFF:
        offered = bank.offered(similar(unit) if similar and unit else ()) if run.loops and not run.simple else []
        if offered:
            again("borrowed", {"templates": True, "formulas": {None: [("borrowed", t) for t in offered]}})
        borrow(bank, plans, run, planner, antt, module, yes, seconds)
    if suggestions is not None and "suggestion" not in OFF:
        cands = [c for k, r in plans.items() if r.status == "unknown" for c in suggestions({"unit": unit, "line": k[1][0], "kind": k[0]})]
        cands = [c for i, c in enumerate(cands) if c not in cands[:i]]
        facts = {}
        for c in cands:
            if c.get("kind") == "invariant" and isinstance(c.get("text"), str):
                facts.setdefault(c.get("loop"), []).append(("suggested", c["text"]))
        types = {c["param"]: (ty(c.get("type")), (("suggested", f"{c['param']}: a suggested type"),)) for c in cands
                 if c.get("kind") == "type" and isinstance(c.get("param"), str) and ty(c.get("type")) is not None}
        if facts or types:
            f2 = dataclasses.replace(f, claims=Suggested(f.claims, types)) if types else None
            again("suggestion", {"templates": True, "formulas": facts}, f2, every=bool(types))
    return plans, run, planner, yes


def learn(bank, unit, run, planner, plans, yes):
    """What AnTT accepted goes to the bank: each theorem's goal with its hypotheses, and the loop facts in words."""
    if bank is None:
        return
    for name, (formulas, hyps) in planner.made.items():
        if name in yes and any(atoms(g) for g in formulas):
            bank.add(formulas, hyps)
    facts = {k for r in plans.values() if r.status in ("proved", "moved") and set(r.theorems) <= set(yes) for k in r.facts}
    bank.learn(unit, [run.said[k][1] for k in facts if run.said.get(k, (0, None))[1]])


def borrow(bank, plans, run, planner, antt, module, yes, seconds):
    """For each site that is still unknown: every path's goal from the helper's proof, or else from a donor's
    hypotheses. Then AnTT, on all of them; without its yes nothing changes."""
    tries = {}
    for k in open_sites(plans, run):
        site, names, tags, ok, t0, lent = run.sites[k], set(), set(), True, time.perf_counter_ns(), False
        for g in site.goals:
            got = planner.prove(g)
            if got is not None:
                names |= got[0]
                tags |= got[1]
                continue
            hyps = bank.fit(g)
            if hyps is None or P.clash([h[0] for h in hyps]):       # hypotheses that cannot all hold prove anything
                ok = False
                break
            name, lent = planner.put(P.theorem([h[0] for h in hyps], list(g.formulas))), True
            tags |= g.tags
            for fm in [*g.formulas, *(h[0] for h in hyps)]:
                for a in atoms(fm):
                    if a in run.info:
                        tags |= g.typed.get(a, run.info[a][0])
            for h in hyps:
                tags |= h[1]
            whole = planner.closed({name}, tags, {h[2] for h in hyps if isinstance(h[2], tuple)})
            if whole is None:
                ok = False
                break
            names |= whole[0]
            tags |= whole[1]
        search = (time.perf_counter_ns() - t0) // 1000
        plans[k].attempts += (("borrow search", search, ok),)
        if ok and lent and P.agree(tags):
            tries[k] = names, tags
    need = set().union(*(n for n, _ in tries.values())) if tries else set()
    got, in_time = verdicts(antt, f"{module}Borrowed", {n: planner.texts[n] for n in need}, seconds)
    for k, (names, tags) in tries.items():
        r = plans[k]
        r.attempts += (("borrowed", sum(antt.times.get(n, 0) for n in names), names <= set(got)),)
        if names <= set(got):
            r.status, r.reason, r.settled = "proved", "", "borrowed"
            r.assumptions, r.theorems = P.said(tags), tuple(sorted(names))
            yes.update({n: got[n] for n in names})
        elif not in_time:
            r.status, r.reason = "not tried", f"AnTT was over the limit of {seconds} s for the step borrowed"


def verdicts(antt, module, texts, seconds):
    """The one place where a borrowed theorem gets its verdict: AnTT's."""
    return accepted(antt, module, texts, seconds)
