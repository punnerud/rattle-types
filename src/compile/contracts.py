"""From what the shared checker says of a function to Rattle `requires` clauses.

Two sources, both about the arguments only:
  moved   an obligation that the helper (shared/prove.py, Planner.plan) moves to a precondition. Its text
          ("if H and H: G and G", over the parameters and len(..)) is parsed again here and written as an AnTT
          proposition: the function's caller must now prove it, and inside the function Rattle may assume it
  given   an entry fact of the tree (Function.given), such as C's `xs[static n]`: len(xs) >= n. In C it is a claim
          that nobody checks. In Rattle it has to be a `requires`: there is no other way to say it

A hypothesis that the width of the type already gives (0 <= a + 2147483648 for an i32) is left out. A text with
anything but + - * of parameters, lengths and numbers is refused (`Untranslated`).

The status of every obligation is the helper's OPINION ("what would be the result if AnTT accepted everything"):
nothing here runs AnTT. That is the point of compile/prove.py: rattle-prove is asked instead.
"""
import ast

from shared import tree as T
from shared import prove as P
from shared.check import check


class Untranslated(Exception):
    pass


def term(e, kinds):
    """A Python expression over the parameters, as an AnTT integer."""
    if isinstance(e, ast.Constant) and isinstance(e.value, int) and not isinstance(e.value, bool):
        return f"pos {e.value}" if e.value >= 0 else f"(pos 0 -ℤ pos {-e.value})"
    if isinstance(e, ast.Name):
        if kinds.get(e.id) != "int":
            raise Untranslated(f"{e.id} is no integer parameter")
        return e.id
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id == "len" and len(e.args) == 1 and isinstance(e.args[0], ast.Name):
        if kinds.get(e.args[0].id) != "list":
            raise Untranslated(f"{e.args[0].id} is no list parameter")
        return f"pos (length {e.args[0].id}.now)"
    if isinstance(e, ast.UnaryOp) and isinstance(e.op, ast.USub):
        return f"(pos 0 -ℤ {term(e.operand, kinds)})"
    if isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Add, ast.Sub, ast.Mult)):
        sign = {ast.Add: "+ℤ", ast.Sub: "-ℤ", ast.Mult: "*ℤ"}[type(e.op)]
        return f"({term(e.left, kinds)} {sign} {term(e.right, kinds)})"
    raise Untranslated(ast.unparse(e))


def atoms(text):
    """The comparisons of "A and B and C", each (python text, ast)."""
    e = ast.parse(text.strip(), mode="eval").body
    parts = e.values if isinstance(e, ast.BoolOp) and isinstance(e.op, ast.And) else [e]
    out = []
    for p in parts:
        if not isinstance(p, ast.Compare) or len(p.ops) != 1:
            raise Untranslated(ast.unparse(p))
        out.append(p)
    return out


def prop(c, kinds):
    l, r = term(c.left, kinds), term(c.comparators[0], kinds)
    op = c.ops[0]
    if isinstance(op, ast.LtE):
        return f"{l} ≤ℤ {r}"
    if isinstance(op, ast.Lt):
        return f"{l} <ℤ {r}"
    if isinstance(op, ast.Eq):
        return f"{l} ≡ {r}"
    if isinstance(op, ast.NotEq):
        return f"{l} ≢ {r}"
    raise Untranslated(ast.unparse(c))


def by_width(c, kinds, lo, hi):
    """Does this comparison hold for every value of the width? Only asked of one integer parameter, linear: then
    it holds everywhere if it holds at both ends."""
    names = {n.id for n in ast.walk(c) if isinstance(n, ast.Name)}
    if len(names) != 1 or kinds.get(next(iter(names))) != "int" or any(isinstance(n, (ast.Mult, ast.Call)) for n in ast.walk(c)):
        return False
    name = next(iter(names))
    code = compile(ast.Expression(c), "<pre>", "eval")
    return all(eval(code, {"__builtins__": {}}, {name: v}) for v in (lo, hi))


def clause(text, kinds, lo, hi, known):
    """One precondition text as an AnTT proposition, or None if the width gives all of it. `known`: the texts of
    comparisons that earlier clauses already require; a hypothesis among them is left out."""
    when, _, then = text.partition(": ") if text.startswith("if ") else ("", "", text)
    hyps = [h for h in (atoms(when[3:]) if when else []) if not by_width(h, kinds, lo, hi) and ast.unparse(h) not in known]
    goals = [g for g in atoms(then) if not by_width(g, kinds, lo, hi)]
    if not goals:
        return None
    for g in goals:
        known.add(ast.unparse(g))
    body = " × ".join(f"({prop(g, kinds)})" for g in goals)
    return " → ".join([f"({prop(h, kinds)})" for h in hyps] + [f"({body})" if hyps and len(goals) > 1 else body])


def plan(f, language, context=None):
    """[(Result of the helper)] for every obligation of f, in the order of the source."""
    run = check(f, language, context)
    if getattr(run, "too_large", False):
        return []
    planner = P.Planner(run)
    return [planner.plan(site) for site in run.sites.values()]


def given(f, kinds, lo, hi):
    """The entry facts of the tree that the type does not give, as (python text, why)."""
    out = []
    for op, l, r, why in getattr(f, "given", ()):
        def py(e):
            if isinstance(e, T.Const):
                return str(e.v)
            if isinstance(e, T.Name):
                return e.id
            if isinstance(e, T.Prim) and e.op == "len" and isinstance(e.args[0], T.Name):
                return f"len({e.args[0].id})"
            if isinstance(e, T.Op) and e.op in ("add", "sub"):
                return f"({py(e.l)} {'+' if e.op == 'add' else '-'} {py(e.r)})"
            raise Untranslated(f"a given fact over {type(e).__name__}")
        a, b = py(l), py(r)
        text = {"le": f"{a} <= {b}", "lt": f"{a} < {b}", "ge": f"{b} <= {a}", "gt": f"{b} < {a}", "eq": f"{a} == {b}"}[op]
        if not by_width(atoms(text)[0], kinds, lo, hi):
            out.append((text, why[1]))
    return out


def requires(f, language, kinds, lo, hi, context=None, use_moved=True, use_given=True):
    """(clauses, report). clauses: AnTT propositions for `requires { .. }`. report: one line per obligation and per
    given fact, saying what became of it."""
    clauses, report, known = [], [], set()
    if use_given:
        for text, why in given(f, kinds, lo, hi):
            c = clause(text, kinds, lo, hi, known)
            if c:
                clauses.append(c)
                report.append(f"given ({why}) -> requires {{ {c} }}")
    for res in plan(f, language, context):
        line = f"{res.kind} at line {res.at[0]}: the helper says {res.status}"
        if res.status == "moved" and use_moved:
            for text in res.preconditions:
                c = clause(text, kinds, lo, hi, known)
                if c and c not in clauses:
                    clauses.append(c)
                    line += f" -> requires {{ {c} }}"
                elif c is None:
                    line += " (the width gives its precondition)"
        elif res.status == "unknown":
            line += f" ({res.reason})"
        report.append(line)
    return clauses, report
