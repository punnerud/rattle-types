"""AnTT as the judge of the obligations of a lowered function, for any adapter (Java, Kotlin, Go): the part that
javaport/anttcheck.py and goport/anttcheck.py share. Nothing here knows a language.

A function goes through shared/demand.py exactly as a Python function does in survey/measure.py: every planned proof
becomes theorem text, and a site is `proved` or `moved` only with the yes of AnTT's kernel for every theorem that it
rests on. The helper's opinion (shared/prove.py Planner, shared/linear.py) is kept beside it, so that the two can be
compared:

  disagreement   the helper planned a proof and AnTT refused it. Counted per site (the site ends `unknown` with the
                 reason "AnTT did not accept a proof that the helper expected") and per theorem (every theorem that
                 the real flow asked for and AnTT refused; a later step may still have settled its site).

Batching. A theorem is named by the hash of its statement and proof, so AnTT's verdict on it is a fact about the
text and can be remembered. `Judge.prefetch` gathers the theorems of many functions (demand.results against a stand-in
that says yes to nothing, which asks for a superset of what the real flow asks for), and sends them to AnTT in runs
of `batch` theorems. A theorem that is refused in a run with others is asked once more in a run of its own, and only
that verdict counts: a refusal can then never come from its neighbours. The real flow afterwards finds its verdicts in
the memory; what it does not find there is asked as usual. With batch=0 nothing is gathered ahead and every function
has its own runs of AnTT, as in survey/measure.py.

Planted faults (FAULTS) change the shared part in this process only, never its files: the text of one method is
taken, one expression in it is replaced, and the method is put back when the run is over.
"""
import collections
import inspect
import os
import textwrap
import time
from pathlib import Path

from shared import check as K, demand as D, prove as P, tree as T
from shared.linear import Lin, Meter, Work

ROOT = Path(__file__).resolve().parent.parent
SCRATCH = ROOT / "scratch" / "anttjvm"
LOW = ["/usr/sbin/taskpolicy", "-b"] if os.path.exists("/usr/sbin/taskpolicy") else []
REFUSED = "AnTT did not accept a proof that the helper expected"


class Collector:
    """Stands in for AnTT while theorems are gathered: it keeps their texts and says yes to nothing."""
    times, late, build = {}, False, None

    def __init__(self):
        self.texts = {}

    def accepted(self, module, texts, limit=None):
        self.texts.update(texts)
        return {}


class Judge:
    """AnTT with a memory of its verdicts by theorem name. It has the interface of prove.Antt, for demand.results."""

    def __init__(self, tag, batch=300, seconds=D.SECONDS):
        self.folder = SCRATCH / tag / "antt"
        self.antt = P.Antt(str(self.folder), str(ROOT), low=LOW)
        self.antt.env["ANTT_CACHE_DIR"] = str(SCRATCH / "antt-cache")       # the libraries' own modules only
        self.batch, self.seconds = batch, seconds
        self.verdict, self.micros, self.texts = {}, {}, {}                  # theorem -> admitted?, AnTT's own time, text
        self.asked = {}                                                      # theorem -> module, in the real flow only
        self.runs, self.wall, self.late_runs, self.alone, self.poisoned = 0, 0.0, 0, 0, []
        self.times, self.late, self.build = {}, False, None
        self.real = False
        self.available = os.path.exists(self.antt.antt)
        if self.available:                                                   # the libraries, once, outside the times
            self.antt.accepted("Warm", dict([P.theorem([], [("ne", Lin(1))])]))
            self.build = self.antt.build

    def run(self, module, texts, limit):
        """One run of AnTT: ({admitted name: microseconds}, in time)."""
        t = time.perf_counter()
        yes = self.antt.accepted(module, texts, limit)
        self.wall += time.perf_counter() - t
        self.runs += 1
        if self.antt.late:
            self.late_runs += 1
            return {}, False
        self.micros.update(self.antt.times)
        return yes, True

    def ask(self, module, texts, limit):
        """Verdicts for theorems that have none yet. False if AnTT was over the limit: then nothing is remembered."""
        yes, ok = self.run(module, texts, limit)
        if not ok:
            return False
        no = [n for n in texts if n not in yes]
        if len(texts) > 1:
            for n in no:                             # refused among others: its verdict is that of a run of its own
                one, ok = self.run(module + "Alone", {n: texts[n]}, limit)
                self.alone += 1
                if not ok:
                    continue                         # no verdict: it will be asked again
                if one:
                    self.poisoned.append(n)
                    yes[n] = one[n]
                self.verdict[n] = n in one
        else:
            for n in no:
                self.verdict[n] = False
        for n in yes:
            self.verdict[n] = True
        self.texts.update(texts)
        return True

    def accepted(self, module, texts, limit=None):
        self.late = False
        new = {n: t for n, t in texts.items() if n not in self.verdict}
        if new:
            self.ask(module, new, limit)
            if any(n not in self.verdict for n in new):
                self.late, self.times = True, {}
                return {}
        self.times = {n: self.micros.get(n, 0) for n in texts}
        if self.real:
            for n in texts:
                self.asked.setdefault(n, module)
        return {n: self.micros.get(n, 0) for n in texts if self.verdict[n]}

    def opinion(self, f, lang, context=None):
        """The helper's opinion on each site, {key: status}, and the theorems that the flow may ask for: the plans
        of demand.results where AnTT says yes to nothing. Also (too large?, the run)."""
        c = Collector()
        plans, run, _, _ = D.results(f, lang, c, "Gather", context)
        said = {k: ("moved" if r.preconditions else "proved") if r.status == "unknown" and r.reason == REFUSED else r.status
                for k, r in plans.items()}
        return said, c.texts, run

    def prefetch(self, texts):
        """Verdicts for these theorems, `batch` to a run."""
        todo = sorted(n for n in texts if n not in self.verdict)
        for i in range(0, len(todo), self.batch):
            part = {n: texts[n] for n in todo[i:i + self.batch]}
            self.ask(f"Batch{i // self.batch:04}", part, self.seconds * 4)

    def judge(self, f, lang, name, context=None, opinion=None):
        """One function, with AnTT as the judge: a row with every site's result and the helper's opinion."""
        said, texts, run0 = opinion or self.opinion(f, lang, context)
        runs, wall = self.runs, self.wall
        self.real = True
        t = time.perf_counter()
        try:
            plans, run, planner, yes = D.results(f, lang, self, "F", context, unit=name, seconds=self.seconds)
        finally:
            self.real = False
        row = {"name": name, "seconds": time.perf_counter() - t, "antt runs": self.runs - runs, "antt wall": self.wall - wall,
               "large": bool(getattr(run, "too_large", False)), "sites": [], "theorems": set()}
        if row["large"]:                             # the checker says nothing: every place that would be a site
            for kind, at in places(f, lang):
                row["sites"].append({"kind": kind, "at": at, "helper": "not tried", "result": "not tried", "reason": D.missing(run)[1]})
            return row
        for (kind, at), r in plans.items():
            no = [n for n in r.theorems if self.verdict.get(n) is False] if r.reason == REFUSED else []
            row["sites"].append({"kind": kind, "at": at, "helper": said.get((kind, at), "?"), "result": r.status, "reason": r.reason,
                                 "dead": r.status == "unknown" and dead_only(run, run.sites.get((kind, at))),
                                 "settled": r.settled, "trivial": r.trivial, "assumes": [list(a) for a in r.assumptions],
                                 "theorems": len(r.theorems), "refused": no, "preconditions": list(r.preconditions)})
            if r.theorems and r.status in ("proved", "moved"):
                row["theorems"] |= set(r.theorems)
        row["antt micros"] = sum(self.micros.get(n, 0) for n in row["theorems"])
        row["theorems"] = len(row["theorems"])
        return row

    def refused(self):
        """{theorem: (module, text)} of what the real flow asked for and AnTT refused, borrowed tries apart."""
        return {n: (m, self.texts.get(n, "")) for n, m in self.asked.items() if self.verdict.get(n) is False and not m.endswith("Borrowed")}

    def cost(self):
        return {"AnTT runs": self.runs, "AnTT wall seconds": round(self.wall, 2), "theorems with a verdict": len(self.verdict),
                "admitted": sum(self.verdict.values()), "refused": sum(not v for v in self.verdict.values()),
                "AnTT's own seconds for them (elaboration and kernel)": round(sum(self.micros.get(n, 0) for n in self.verdict) / 1e6, 2),
                "runs over the limit": self.late_runs, "theorems asked once more alone": self.alone,
                "refused among others, admitted alone": len(self.poisoned), "batch": self.batch, "kernel": self.build}


def judged(judge, trees, lang, batch):
    """({name: row}, crashes of the checker) of these functions. With batch, all their theorems go to AnTT ahead,
    many to a run."""
    opinions, crashes = {}, []
    for name, f in trees.items():
        try:
            opinions[name] = judge.opinion(f, lang)
        except Exception as e:
            crashes.append(f"{name}: {type(e).__name__}: {e}"[:300])
    if batch:
        every = {}
        for _, texts, _ in opinions.values():
            every.update(texts)
        judge.prefetch(every)
    rows = {}
    for name, f in trees.items():
        if name in opinions:
            rows[name] = judge.judge(f, lang, name, opinion=opinions[name])
    return rows, crashes


def dead_only(run, site):
    """Is this site without a proof only on paths that cannot be taken? True if every path's goal either has the
    helper's proof or has hypotheses that contradict each other (the helper's opinion again: it settles nothing).
    The helper looks for a proof among the hypotheses that share a number with the goal; a goal about the fresh
    number of a Wrap shares none with the comparison that closes its path."""
    if site is None or site.stuck or not site.goals:
        return False
    open_ = [g for g in site.goals if P.proof(run, g) is None]
    try:
        Meter.left = 10 ** 7
        return bool(open_) and all(P.clash([h[0] for h in g.hyps if h[0][0] != "prop"]) for g in open_)
    except Work:
        return False


def places(f, lang):
    """(kind, place) of every node that states an obligation: for a function that the checker gives up on."""
    out = []
    for n in T.walk(f.body):
        if isinstance(n, T.Item) or type(n).__name__ == "Reslice":
            out.append(("index", n.at))
        elif isinstance(n, (T.Op, T.Aug)) and getattr(n, "op", None) in T.DIVISIONS:
            out.append(("divisor", n.at))
        elif isinstance(n, (T.Op, T.Aug)) and getattr(n, "op", None) in T.SHIFTS and lang.errors.get("shift"):
            out.append(("shift", n.at))
    return out


class Tally:
    """Counts over the rows of one language and one kind of sample."""
    STATES = ("proved", "moved", "unknown", "not tried", "none", "refuted")

    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    def report(self, judge=None, examples=12):
        sites = [(r, s) for r in self.rows for s in r["sites"]]
        c = collections.Counter(s["result"] for _, s in sites)
        h = collections.Counter(s["helper"] for _, s in sites)
        change = collections.Counter(f"{s['helper']} -> {s['result']}" for _, s in sites if s["helper"] != s["result"])
        dis = [(r, s) for r, s in sites if s["reason"] == REFUSED]
        real = [(r, s) for r, s in sites if s["result"] != "none"]
        kinds = collections.Counter(f"{s['kind']}: {s['result']}" for _, s in real)
        why = collections.Counter(s["reason"][:80] for _, s in sites if s["result"] == "unknown")
        ran = [r for r in self.rows if r.get("theorems")]
        pick = lambda xs, q: round(sorted(xs)[min(len(xs) - 1, int(len(xs) * q))], 4) if xs else None
        out = {"functions": len(self.rows), "functions too large for the checker": sum(r["large"] for r in self.rows),
               "sites": len(sites), "sites with an obligation": len(real),
               "with AnTT as the judge": {k: c[k] for k in self.STATES if c[k]},
               "proved, of them trivial (no unknowns in the goal)": sum(1 for _, s in sites if s["result"] == "proved" and s.get("trivial")),
               "proved, by the step that settled it": dict(collections.Counter(s.get("settled") or "?" for _, s in sites if s["result"] == "proved")),
               "the helper's opinion": {k: h[k] for k in self.STATES if h[k]},
               "sites where the two differ": dict(change),
               "disagreements (the helper planned a proof, AnTT refused, the site is unknown)": len(dis),
               "by kind": dict(sorted(kinds.items())), "unknown, why": why.most_common(8),
               "unknown only on paths that cannot be taken (their hypotheses contradict each other; the helper finds no proof there)":
                   sum(1 for _, s in sites if s.get("dead")),
               "functions with a theorem": len(ran),
               "seconds per function, checker and AnTT (median, 95%, most)": [pick([r["seconds"] for r in self.rows], q) for q in (.5, .95, 1)],
               "AnTT's own seconds per function with a theorem (median, 95%, most)":
                   [pick([r.get("antt micros", 0) / 1e6 for r in ran], q) for q in (.5, .95, 1)],
               "AnTT wall seconds per function with a run of its own (median, 95%, most)":
                   [pick([r["antt wall"] for r in self.rows if r["antt runs"]], q) for q in (.5, .95, 1)],
               "functions with a run of AnTT of their own": sum(1 for r in self.rows if r["antt runs"]),
               "disagreeing sites": [{"function": r["name"], "kind": s["kind"], "at": list(s["at"]) if isinstance(s["at"], tuple) else s["at"],
                                      "helper": s["helper"], "theorems": [judge.texts.get(n, n) if judge else n for n in s["refused"]]}
                                     for r, s in dis[:examples]]}
        return out


# ---- planted faults: one rule of the shared part's reading of a new node, or of the theorem's text, is made wrong
def _weak_wrap_text(original):
    """The upper end of a width, as a hypothesis of a theorem, written one too high: z <= hi + 1."""
    tops = {(1 << b) - 1 for b in (7, 8, 15, 16, 31, 32, 63, 64)}

    def theorem(hyps, goals):
        weak = [("le", Lin(h[1].const - 1, dict(h[1].parts))) if h[0] == "le" and -h[1].const in tops and len(h[1].parts) == 1
                and h[1].parts[0][1] == 1 and h[1].parts[0][0][0] == "z" else h for h in hyps]
        return original(weak, goals)
    return theorem


FAULTS = {  # name: (what, where, [(owner, attribute, old text, new text) | (owner, attribute, wrapper)])
    "wrap fits one past the range": (
        "Wrap: a value one above the width's largest is taken to fit, so the wrapped result is the value itself",
        "check.Run.wrap (the hypotheses of every theorem after a Wrap)",
        [(K.Run, "wrap", "self.split(a, Lin(hi) - n, v.tags)", "self.split(a, Lin(hi + 1) - n, v.tags)")]),
    "index lower bound dropped": (
        "index from the start: the goal 0 <= i is left out, only i < len is stated",
        "check.Run.index (the goal of every index theorem)",
        [(K.Run, None, '[("le", low), ("le", n - size + 1)]', '[("le", n - size + 1)]')]),
    "trunc as floor": (
        "truncating division and remainder are given the terms of floor division: quotient and remainder, with their lemmas",
        "check.Run.arith (the term that the theorems state for / and %)",
        [(K.Run, "arith", 'if op in ("floordiv", "floormod"):', 'if op in ("floordiv", "floormod", "truncdiv", "truncmod"):'),
         (K.Run, "arith", '"quot" if op == "floordiv" else "rem"', '"quot" if op in ("floordiv", "truncdiv") else "rem"')]),
    "wrap bound one off in the text": (
        "Wrap: the planner knows z <= hi, the theorem's text says z <= hi + 1 (the range off by one in the text only)",
        "prove.theorem (the text that AnTT reads)",
        [(P, "theorem", _weak_wrap_text)]),
    "reslice order dropped": (
        "Reslice: the goal lo <= hi is left out",
        "check.Run.reslice (the goal of every slice-expression theorem)",
        [(K.Run, "reslice", 'goals = [("le", -a), ("le", a - b)]', 'goals = [("le", -a)]')]),
    "capacity one above the length": (
        "cap: the capacity is taken to be above the length, where Go promises only that it is not below",
        "check.Run.capacity (a hypothesis of every theorem about a capacity)",
        [(K.Run, "capacity", 's.add("le", n - t, v.tags)', 's.add("le", n - t + 1, v.tags)')]),
}


def plant(name):
    """Plants the fault and returns the function that takes it out again."""
    undo = []
    for change in FAULTS[name][2]:
        owner, attr = change[0], change[1]
        if len(change) == 3:
            old = getattr(owner, attr)
            setattr(owner, attr, change[2](old))
            undo.append((owner, attr, old))
            continue
        if attr is None:                             # the method that holds the text
            attr = next(k for k, v in vars(owner).items() if inspect.isfunction(v) and change[2] in inspect.getsource(v))
        now = getattr(owner, attr)
        src = getattr(now, "_text", None) or textwrap.dedent(inspect.getsource(now))
        if src.count(change[2]) != 1:
            raise RuntimeError(f"fault {name!r}: the text to change is not there exactly once in {attr}")
        space = {}
        src = src.replace(change[2], change[3])
        exec(compile(src, f"<fault: {name}>", "exec"), vars(K), space)
        space[attr]._text = src
        undo.append((owner, attr, now))
        setattr(owner, attr, space[attr])

    def out():
        for owner, attr, old in reversed(undo):
            setattr(owner, attr, old)
    return out
