"""The Python adapter of the tool: functions of a file, their hashes, and what the local checker finds.

A function is read as the index reads it (index/coretree.py): lowered from the function and its module alone, with
no project around it and no stubs. The tree that is hashed is the tree that is checked, so a local finding is
about exactly the code that the hash names. Nothing is imported or run: the file is parsed only.

No finding here is a proof. `shared/check.py` states the obligations and `shared/prove.py` plans a proof for each;
the plan is a text that only AnTT can judge. So the local words are:

    planned         the helper has a proof plan (or a plan that moves the condition to the caller). No kernel has
                    judged it
    unknown         the helper found no plan; `reason` says what is missing
    not tried       the checker gave up within its budget; this is not `unknown`
    no obligation   the site needs nothing proved (for one reason that `assumptions` may list)
"""
import ast
import hashlib
import sys

from index import coretree as C
from index import features as X
from pyport.lang import PYTHON
from shared import assume as A
from shared import check as K
from shared import demand
from shared import prove as P

from . import source

LANGUAGE = "python"
EXTENSIONS = (".py", ".pyw")
DIVISION, SHIFT = (ast.FloorDiv, ast.Mod, ast.Div), (ast.LShift, ast.RShift)
LOCAL = {"proved": "planned", "moved": "planned", "unknown": "unknown", "not tried": "not tried", "none": "no obligation"}
KIND = {"divisor": "division"}               # the checker's word -> the word that is printed


class SourceError(Exception):
    """The file is not Python that this interpreter can parse."""


def syntactic_sites(fn):
    """(kind, node) of every place of a function that can carry an obligation, in the order of the text: divisions
    (`/`, `//`, `%` that is not text formatting), items `a[i]` that are not slices, shifts. The same list, in the
    same order, as survey/sample.py's `sites`, which numbered the obligations of the index's rows."""
    out, skip = [], set()
    for n in ast.walk(fn):
        if isinstance(n, ast.AnnAssign):
            skip.add(id(n.annotation))
        elif isinstance(n, ast.arg) and n.annotation:
            skip.add(id(n.annotation))
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.returns:
            skip.add(id(n.returns))
    todo = list(reversed(fn.body))
    while todo:
        n = todo.pop()
        if id(n) in skip:
            continue
        if isinstance(n, (ast.BinOp, ast.AugAssign)):
            left = n.left if isinstance(n, ast.BinOp) else n.target
            text = isinstance(left, ast.JoinedStr) or isinstance(left, ast.Constant) and isinstance(left.value, (str, bytes))
            if isinstance(n.op, DIVISION) and not (isinstance(n.op, ast.Mod) and text):
                out.append(("division", n))
            elif isinstance(n.op, SHIFT):
                out.append(("shift", n))
        elif isinstance(n, ast.Subscript) and not isinstance(n.slice, ast.Slice):
            out.append(("index", n))
        todo += ast.iter_child_nodes(n)
    return sorted(out, key=lambda x: (x[1].lineno, x[1].col_offset, -x[1].end_lineno, -x[1].end_col_offset))


class Module:
    """One parsed file: its functions with their identities."""

    def __init__(self, data):
        self.data = data
        self.raw_lines = data.splitlines(keepends=True)
        self._text = None
        try:
            self.tree = X.parse(data)
            self.functions, self.failed = C.describe_tree(self.tree, self.raw_lines, feats=False)
        except (SyntaxError, ValueError) as e:
            line = getattr(e, "lineno", None)
            raise SourceError(f"not parsed as Python {'.'.join(map(str, sys.version_info[:2]))}: "
                              f"{getattr(e, 'msg', None) or e}" + (f" (line {line})" if line else "")) from None
        except RecursionError:
            raise SourceError("nested too deeply to be parsed or hashed on this platform") from None

    def text(self):
        if self._text is None:
            self._text = source.text_lines(self.data)
        return self._text

    def find(self, name):
        """The functions that a name means: the qualified name, or its last part if only one function has it."""
        exact = [d for d in self.functions if d["qualname"] == name]
        if exact:
            return exact
        return [d for d in self.functions if d["qualname"].endswith("." + name) or d["def"].name == name]


def identity(d):
    return {"name": d["qualname"], "line": d["line"], "end_line": d["end_line"], "unit": d["unit"],
            "anchor": d["anchor"].hex(), "hash": d["hash"].hex(), "shape": d["shape"].hex(), "nodes": d["nodes"]}


def assumption(cls, text):
    return {"class": cls, "grade": A.grade([cls]), "text": text, "means": A.TEXT.get(cls, "an assumption of a class that this tool does not know: counted as guessed")}


def plans_of(d, language, antt=None, context=None, tree=None):
    """(run, planner, {site key: Result}) of one function of any language: the helper's plans, or, with a kernel, what
    it accepted of them."""
    f = d["tree"] if tree is None else tree
    if antt is None:
        run = K.check(f, language, context)
        planner = P.Planner(run)
        return run, planner, {key: planner.plan(site) for key, site in run.sites.items()}
    plans, run, planner, _ = demand.results(f, language, antt, antt.module_name(d), context, unit=d["qualname"])
    return run, planner, plans


def judge_words(r, antt, planner, detail):
    """The words of one result, the same in every language: status, grade, guessed, moved_to_caller, local."""
    grade = A.grade(r.assumptions)
    local = {"status": LOCAL.get(r.status, r.status), "grade": grade if r.status in ("proved", "moved", "none") else None,
             "assumptions": [assumption(c, t) for c, t in r.assumptions]}
    if antt is not None and r.status in ("proved", "moved"):
        local["status"] = "proved (local)"
        local["judged_by"] = "AnTT " + str(getattr(antt, "build", "") or "")
    if r.known:
        local["known"] = list(r.known)
    if r.status == "moved":
        local["moved_to_caller"] = True
        local["preconditions"] = list(r.preconditions)
        if r.example:
            local["satisfiable_by"] = r.example       # arguments that meet the precondition: it can be met at all
    if r.status in ("unknown", "not tried") or r.status == "none" and r.reason:
        local["reason"] = r.reason
    if r.trivial:
        local["trivial"] = True
    if detail and r.theorems:
        texts = [planner.texts[t] for t in r.theorems]
        local["plan"] = {"theorems": len(texts), "sha256": hashlib.sha256("\n".join(texts).encode()).hexdigest()}
    settled = local["status"] in ("planned", "proved (local)", "no obligation")
    return dict(status=local["status"], grade=local["grade"], guessed=settled and grade == "guessed", moved_to_caller=r.status == "moved", local=local)


def findings(module, d, antt=None, detail=False, context=None, tree=None):
    """The obligation sites of one function with the local words for each. antt: anttrun.Local or None. With a
    kernel, a plan that it accepts is `proved (local)`, and one that it refuses is `unknown`.
    detail: also the proof plan's size and hash (for `explain`)."""
    if not d["unit"]:
        return None
    run, planner, plans = plans_of(d, PYTHON, antt, context, tree)
    _, lines = module.text()
    out = []
    places = syntactic_sites(d["def"])
    keys = [({"division": "divisor"}.get(kind, kind), (x.lineno, x.col_offset, x.end_lineno, x.end_col_offset)) for kind, x in places]
    for n, ((kind, x), key) in enumerate(zip(places, keys)):
        r = plans.get(key)
        site = {"n": n, "kind": kind, "line": x.lineno, "col": x.col_offset,
                "text": source.segment(lines, x.lineno, x.col_offset, x.end_lineno, x.end_col_offset)}
        if r is None:
            status, reason = demand.missing(run)
            site.update(status=status, grade=None, guessed=False, moved_to_caller=False,
                        local={"status": status, "reason": reason, "assumptions": [], "grade": None})
            out.append(site)
            continue
        site.update(judge_words(r, antt, planner, detail))
        out.append(site)
    return {"sites": out, "too_large": bool(getattr(run, "too_large", False)), "other_checker_sites": len(set(plans) - set(keys))}


def features(d):
    """The fingerprint features of a function, for the similarity search only."""
    return C.features(d["tree"])
