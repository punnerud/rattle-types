"""Borrowed proofs: for a goal that the helper finds no proof of, try what was accepted for a goal of the same shape.

A bank keeps, for every theorem that AnTT has accepted, the text of its goal and of the hypotheses that its proof
used, with the unknowns named in the order in which they turn up (prove.Text), so that goals of the same shape in
other functions have the same text. For a new goal, the bank is asked for donors with the same goal text; a donor
fits if each of its hypotheses is, under one naming, the text of a hypothesis that the new goal has on its path.
The result is a THEOREM TO TRY: the new goal from those of its own hypotheses. AnTT decides. What a fit says about
the proof's assumptions is worked out from the new goal's own hypotheses, never copied from the donor.

For loops the bank also keeps the facts that held at every turn, as text over the function's names (formulas.py).
They are offered to other functions as candidates; check.py states what must be proved of each (it holds before the
loop, and a turn keeps it), and AnTT decides again.

A match is by text, so it can miss a donor whose unknowns turn up in another order. It can never make a wrong proof
count: nothing here is a result. DESIGN.md section 11.5.
"""
import copy
import json
import time
from .prove import Text

LIMIT = 400          # hypotheses tried per goal before the search gives up: a count, so that a run can be repeated


def goal_text(formulas):
    t = Text()
    return t, " & ".join(t.formula(f) for f in formulas)


class Bank:
    def __init__(self):
        self.goals, self.facts = {}, {}            # goal text -> [hypothesis texts]; unit -> [fact texts]
        self.searches, self.micros, self.found = 0, 0, 0

    def add(self, formulas, hyps):
        """A theorem that AnTT accepted: the goal's formulas and the hypotheses of its proof."""
        if formulas[0][0] == "prop":
            return
        t, key = goal_text(formulas)
        texts = tuple(t.formula(h) for h in hyps if h[0] != "prop")
        donors = self.goals.setdefault(key, [])
        if texts not in donors and len(donors) < 12:
            donors.append(texts)

    def fit(self, goal):
        """The goal's own hypotheses that a donor's proof would use, or None. Counted and timed: `searches`, `micros`."""
        start = time.perf_counter_ns()
        try:
            if goal.formulas[0][0] == "prop":
                return None
            self.searches += 1
            t, key = goal_text(goal.formulas)
            mine = [h for h in goal.hyps if h[0][0] != "prop"]
            left = [LIMIT]
            for donor in self.goals.get(key, ()):
                got = self.place(donor, 0, t, mine, [], left)
                if got is not None:
                    self.found += 1
                    return got
            return None
        finally:
            self.micros += (time.perf_counter_ns() - start) // 1000

    def place(self, donor, i, names, mine, chosen, left):
        if i == len(donor):
            return chosen
        for h in mine:
            left[0] -= 1
            if left[0] < 0:
                return None
            t = copy.copy(names)
            t.names, t.props, t.lemmas = dict(names.names), dict(names.props), dict(names.lemmas)
            if t.formula(h[0]) == donor[i] and h not in chosen:
                got = self.place(donor, i + 1, t, mine, chosen + [h], left)
                if got is not None:
                    return got
        return None

    def learn(self, unit, texts):
        if texts:
            self.facts[unit] = sorted(set(self.facts.get(unit, [])) | set(texts))

    def offered(self, units):
        """Loop facts of these units, as candidates for another function."""
        return [t for u in units for t in self.facts.get(u, ())]

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"goals": {k: [list(d) for d in v] for k, v in sorted(self.goals.items())}, "facts": dict(sorted(self.facts.items()))}, f, indent=0, ensure_ascii=False)

    def load(self, path):
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        self.goals = {k: [tuple(d) for d in v] for k, v in got["goals"].items()}
        self.facts = dict(got["facts"])
        return self
