"""The rule of cover, for every language: a function with a Rattle type is covered as a whole, and so is whatever it calls.

A language adapter gives one `Unit` for each function and gets back the list of what is wrong. Everything that is said here is
said once for all languages:

  - in every function: a value of a type with a condition that is made (`refine.Meets`) must be shown to meet it;
  - in a covered function: every obligation must be shown with nothing moved to the caller, no `raise` may be reached, code that
    the adapter does not read is an error, and so is a call that leaves what is covered;
  - an obligation that the checker never came to is reported and not passed over;
  - a function that is marked weak promises less: what the checker understands and cannot show is an error there too, and what it
    cannot follow is a WARNING, never silence. A covered function may not call it.

The adapter has to give an INDEPENDENT list of the places that make such a value (`Unit.makes`): the tree is what the adapter
understood, so a gap in it cannot be found by looking at the tree.
"""
import re
from dataclasses import dataclass, field, fields, is_dataclass, replace

from . import refine
from . import tree as T

RISK = {"division": "the divisor may be 0", "index": "the index may be out of range", "shift": "the shift count may be negative",
        "nil": "the reference may be null", "overflow": "the number may leave its width", "panic": "this place may be reached"}


@dataclass
class Unit:
    """One function as its adapter understood it. Columns count from 1 in `line, col`, and as `at` does in the tree."""
    name: str                        # as a T.Call names it
    short: str                       # as a person reads it
    file: str
    line: int
    tree: object                     # T.Function, or None if the adapter does not read all of it
    why: tuple = ()                  # then: what it does not read
    asks: str = ""                   # why all of it has to be covered ("has a Rattle type in its signature"), or ""
    trust: bool = False              # nothing in it is checked, by a written reason
    body: bool = True                # False: only declared here
    calls: dict = field(default_factory=dict)    # what it names: {unit: None}, or for one that is no unit here: covered | trusted | listed | known | ""
    makes: tuple = ()                # (line, col, what): every place that makes a value of such a type, found without the tree
    always: tuple = ()               # (line, col, what): wrong whether it is covered or not
    inside: tuple = ()               # (line, col, what): wrong if it is covered
    weak: bool = False               # what cannot be followed in it is a warning
    notes: tuple = ()                # (line, col, kind of the obligation that says it better, or "", what): that, as the adapter found it


@dataclass
class Words:
    """How a language says it."""
    trust: str                       # what a person writes: "//rattle:trust REASON"
    safe: str                        # "//rattle:safe"
    stop: str = "panic"              # what a function that is not covered may end in
    risk: dict = field(default_factory=dict)
    column: int = 0                  # what to add to a site's column (0-based) to get the tree's `at` column


def shown(site):
    """Is this obligation met with nothing left for the callers?"""
    return site["status"] in ("planned", "proved (local)", "no obligation") and not site["moved_to_caller"]


# What only says that a number is within its machine type: (width bounds of) signed types, and 0 <= c <= 65535 of a char.
MACHINE = re.compile(r"0 <= .+ \+ (128|32768|2147483648|9223372036854775808)|\S+ <= (127|32767|2147483647|9223372036854775807)")


def plainly(text):
    """One precondition of prove.py, `if A and B: C`, to stand after "only if": `C, given A`. Machine ranges are left out."""
    m = re.fullmatch(r"if (.*?): (.*)", text)
    if not m:
        return text
    guard = [g for g in m[1].split(" and ") if not MACHINE.fullmatch(g)]
    chars = {g[:-9] for g in guard if g.endswith(" <= 65535")}
    guard = [g for g in guard if not (g.endswith(" <= 65535") or g.startswith("0 <= ") and g[5:] in chars)]
    return f"{m[2]}, given {' and '.join(guard)}" if guard else m[2]


def when(site):
    text = "; ".join(plainly(x) for x in site["local"].get("preconditions", ()))
    return text if text and len(text) <= 80 else ""


HELP = "If the rest cannot happen, test the value first, or say a wider range in the line"


def shows(known, conds):
    """The range that was shown, where another one was asked for."""
    low, high = [], []
    for k, (op, c) in zip(known, conds):
        if k is not None and op in ("ge", "gt"):
            low.append(c + (op == "gt") - k)
        elif k is not None and op in ("le", "lt"):
            high.append(c - (op == "lt") + k)
    if not low and not high:
        return "finds no end of it, up or down" if known and {op for op, _ in conds} <= {"ge", "gt", "le", "lt"} else ""
    return f"can show {f'{max(low)} <= ' if low else ''}self{f' <= {min(high)}' if high else ''}"


def broken(site, name, conds):
    """What to say of a value that is not shown to meet the condition of its type."""
    need, r = f"{name} needs {refine.shown(conds)}", site["local"]
    if re.search(r"\bself\b", name):                          # the range stands in the line itself: it is not said twice
        need = refine.shown(conds)
        if site["status"] == "unknown" and "by its constants" in (r.get("reason") or ""):
            return f"this value breaks its type: {need}"
        if known := shows(r.get("known") or (), conds):
            return f"not shown: {need}. The checker {known}. {HELP}"
        only = f" It is so only if {when(site)}." if site["moved_to_caller"] and when(site) else ""
        return f"not shown: {need}.{only} {HELP}"
    if site["status"] == "unknown" and "by its constants" in (r.get("reason") or ""):
        return f"this value breaks its type: {need}"
    if site["moved_to_caller"] and when(site):
        return f"not shown to be a {name}: {need}. It is one only if {when(site)}. {HELP}"
    return f"not shown to be a {name}: {need}. {HELP}"


def covered(units):
    """{unit: why all of it has to be covered}: every function that asks for it, and whatever it calls."""
    out = {u.name: u.asks for u in units.values() if u.asks and not u.trust and not u.weak}
    todo = list(out)
    while todo:
        name = todo.pop()
        for c in units[name].calls:
            if c in units and c not in out and not units[c].trust and not units[c].weak:
                out[c] = f"is called by {units[name].short}, which has to be covered"
                todo.append(c)
    return out


def guarded(x):
    """The tree with the obligation that it is not reached before each `raise`."""
    if isinstance(x, tuple):
        out = []
        for y in x:
            if isinstance(y, T.Raise):
                out.append(T.Do(refine.Never(at=y.at), at=y.at))
            out.append(guarded(y))
        return tuple(out)
    if isinstance(x, T.Loose) and is_dataclass(x):
        new = {f.name: guarded(getattr(x, f.name)) for f in fields(x) if isinstance(getattr(x, f.name), (tuple, T.Loose))}
        return replace(x, **{k: v for k, v in new.items() if v is not getattr(x, k)}) if new else x
    return x


def leaves(u, units, words):
    """The calls of a covered function that leave what is covered."""
    for x in T.walk(u.tree.body):
        if isinstance(x, T.Call) and x.fn in units and units[x.fn].weak:
            yield *x.at[:2], f"{u.short} calls {units[x.fn].short}, which is only weakly covered: it may {words.stop}"
        elif isinstance(x, T.Call) and x.fn not in units and u.calls.get(x.fn) not in ("covered", "trusted", "listed"):
            why = f"it may {words.stop} for some arguments, or nobody has looked" if u.calls.get(x.fn) == "known" else f"it has no Rattle type and no {words.safe}"
            yield *x.at[:2], f"{u.short} calls {x.fn}, which is not covered: {why}. Put the call in a function of its own with {words.trust}, if you know that it is fine"


def due(tree, is_covered):
    """(kind, line, column, node) of every place of a tree that must have an obligation."""
    for x in T.walk(tree.body):
        if isinstance(x, refine.Meets):
            yield "type", *x.at[:2], x
        elif is_covered:
            kind = "division" if isinstance(x, (T.Op, T.Aug)) and x.op in T.DIVISIONS else "shift" if isinstance(x, (T.Op, T.Aug)) and x.op in T.SHIFTS else "nil" if isinstance(x, T.NonNil) else None
            if kind:
                yield kind, *x.at[:2], x


def weakly(u, units, findings, words, risk, asked):
    """(errors, warnings) of a function that is marked weak: [(line, column, what)]."""
    if u.tree is None:
        return [*u.always, *((l, c, f"{what}, in a function that the checker does not read") for l, c, what in u.makes)], [(u.line, 1, f"nothing else in {u.short} is checked, for the checker does not read: {'; '.join(sorted(u.why))}")]
    errors, warnings, seen = list(u.always), [], set()
    for x in T.walk(u.tree.body):
        if isinstance(x, T.Raise) and x.at:
            warnings.append((*x.at[:2], f"not followed: it may {words.stop} here"))
        elif isinstance(x, T.Call) and x.fn not in asked and not (x.fn in units and units[x.fn].trust) and u.calls.get(x.fn) not in ("covered", "trusted", "listed"):
            warnings.append((*x.at[:2], f"not followed: {units[x.fn].short if x.fn in units else x.fn}()"))
    places, got = {(kind, l, c - words.column): x for kind, l, c, x in due(u.tree, True)}, findings(u, u.tree)
    notes = {(kind, l, c - 1) for l, c, kind, _ in u.notes if kind}
    if got["too_large"]:
        errors += [(l, c, f"{what}, in a function that is too large to check") for l, c, what in u.makes]
        return errors, together([*warnings, (u.line, 1, f"{u.short} is too large to check"), *((l, c, what) for l, c, _, what in u.notes)])
    for s in got["sites"]:
        key = s["kind"], s["line"], s["col"]
        x, at = places.pop(key, None), (s["line"], s["col"] + 1)
        if shown(s):
            seen.add(key)
            continue
        if s["kind"] == "type":
            if x is not None:
                errors.append((*at, broken(s, x.name, x.conds)))
        elif s["moved_to_caller"] or "by its constants" in (s["local"].get("reason") or ""):
            seen.add(key)
            errors.append((*at, f"{said(risk, s)}{f' (it is not if {when(s)})' if when(s) else ''}. Test it first, also in a function that is only weakly covered"))
        elif key not in notes and not steady(x):
            warnings.append((*at, f"{said(risk, s)}: the checker cannot tell"))
    for (kind, l, c), x in places.items():
        (errors if kind == "type" else warnings).append((l, c + 1, (f"not shown to be a {x.name}" if kind == "type" else risk[kind]) + ": the checker did not come to this place"))
    return errors, together(warnings + [(l, c, what) for l, c, kind, what in u.notes if not kind or (kind, l, c - 1) not in seen])


def said(risk, s):
    """What may go wrong here. A map has keys, and no range."""
    if s["kind"] == "index" and "a map may lack the key" in (s["local"].get("reason") or ""):
        return "the key may not be there"
    return risk.get(s["kind"], s["kind"])


def steady(x):
    """Is this a division by a number that is written there and is not 0? Then only a value of a wrong type can make it fail."""
    by = x.r if isinstance(x, T.Op) else x.e if isinstance(x, T.Aug) else None
    return isinstance(by, T.Const) and type(by.v) in (int, float) and by.v != 0 and x.op in T.DIVISIONS


def together(warnings, start="not followed: "):
    """One warning for all that is not followed on a line."""
    out, lines = [], {}
    for l, c, what in sorted(set(warnings)):
        if what.startswith(start):
            lines.setdefault(l, []).append((c, what[len(start):]))
        else:
            out.append((l, c, what))
    return out + [(l, xs[0][0], start + ", ".join(dict.fromkeys(what for _, what in xs))) for l, xs in lines.items()]


def problems(units, findings, words, warnings=None):
    """[(file, line, column, what)], and the same of what is no error added to the list `warnings`. units: [Unit]; findings(unit, tree) -> {"sites": [...], "too_large": bool}, as Adapter.findings."""
    units, out = {u.name: u for u in units}, []
    asked, risk = covered(units), {**RISK, **words.risk}
    for u in units.values():
        name = u.name
        if u.trust or not u.body and name not in asked:
            continue
        say = lambda items: out.extend((u.file, *x) for x in items)
        if u.weak:
            errors, warned = weakly(u, units, findings, words, risk, asked)
            say(errors)
            if warnings is None:                               # nobody would see them
                say(warned)
            else:
                warnings += sorted({(u.file, *x) for x in warned})
            continue
        must = f"{u.short} {asked.get(name)}, so all of it has to be covered"
        say(u.always)
        if name in asked:
            say(u.inside)
        if u.tree is None:
            if name in asked:
                say(u.makes)
                say([(u.line, 1, f"{must}, and the checker does not read: {'; '.join(sorted(u.why))}")])
            else:
                say((l, c, f"{what}, in a function that the checker does not read ({'; '.join(sorted(u.why))})") for l, c, what in u.makes)
            continue
        tree = guarded(u.tree) if name in asked else u.tree
        if name in asked:
            say(leaves(u, units, words))
        places = {(kind, l, c - words.column): x for kind, l, c, x in due(tree, name in asked)}
        if name not in asked and not places:
            continue
        got = findings(u, tree)
        if got["too_large"]:
            say([(u.line, 1, f"{u.short} is too large to check")])
            continue
        for s in got["sites"]:
            places.pop((s["kind"], s["line"], s["col"]), None) if s["kind"] != "type" else None
            if s["kind"] == "type":
                x = places.pop(("type", s["line"], s["col"]), None)
                if not shown(s) and x is not None:
                    say([(s["line"], s["col"] + 1, broken(s, x.name, x.conds))])
            elif name in asked and not shown(s):
                but = f" (it is not if {when(s)})" if when(s) else ""
                say([(s["line"], s["col"] + 1, f"{said(risk, s)}{but}. {must}")])
        for (kind, l, c), x in places.items():
            say([(l, c + 1, (f"not shown to be a {x.name}" if kind == "type" else risk[kind]) + ": the checker did not come to this place")])
    return sorted(set(out))
