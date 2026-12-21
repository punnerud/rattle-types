"""The tests of the commands for several agents (deps, impact, claim, release, claims, merge-check, guard, hook, and
`check --project`). cli/tests.py runs them with its own harness: every check runs the built zipapp as a process, and
every planted fault runs the same check with one thing broken on purpose and must make it fail.

What is checked:

  merge-check   planted conflicts are found: a parameter order changed under a new caller, a constant changed under a
                new reader, one function written by both in lines that git merges, a guard removed under a new call
                with a constant that breaks the moved precondition, a checked result changed under a new caller.
                Planted non-conflicts are not flagged: a body changed under a new caller, a function moved in its
                file, the same change on both sides. An edge that the records cannot resolve is `cannot tell`.
                Nothing of the working tree, the index or the refs changes
  impact        functions written, interfaces changed with their kind, readers that were not written, the set to
                recheck and what got worse
  claims        the file format (LF, forward slashes, sorted keys); write and dependency collisions refuse a claim,
                --force overrides and records it; staleness; release; a claim on another branch is seen
  guard, hook   the staged change against claims of others and its own old results; the hook is a Python file that
                is written only when asked, never over a hook of somebody else, and blocks a real commit
  deps          what a function reads and who reads it; `check --project` says which context each result used
"""
import json
import os
import subprocess
import sys

CORE = '''LIMIT = 10
TABLE = (1, 2, 3)


def scale(value: int, factor: int) -> int:
    return value * factor


def ratio(a: int, b: int) -> int:
    if b == 0:
        return 0
    return a // b


def first(xs: list):
    if not xs:
        return None
    return xs[0]


def total(xs: list) -> int:
    s = 0
    n = len(xs)
    i = 0
    while i < n:
        s += xs[i]
        i += 1
    done = True
    if done:
        s += 0
    return s


def bounded(n: int) -> int:
    return n % LIMIT


def helper(x):
    return [x, x]


def uses_helper(x):
    return helper(x)[1]


class Box:
    def __init__(self, items):
        self.items = list(items)

    def size(self):
        return len(self.items)

    def head(self):
        return self.items[0]
'''

APP = '''from .core import scale, ratio, LIMIT, Box
from . import core


def run(x: int) -> int:
    return scale(x, 2)


def share(a: int, b: int) -> int:
    return ratio(a, b)


def cap(n: int) -> int:
    return min(n, LIMIT)


def dyn(obj, name):
    return getattr(obj, name)()


def through(obj):
    return obj.size()


def boxed(xs):
    return Box(xs).size()
'''

FILES = {"pkg/__init__.py": "", "pkg/core.py": CORE, "pkg/app.py": APP, "notes.txt": "one\n", ".gitignore": "ignored/\n"}


def swap(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)


# every scenario: (name, what A does, what B does); an edit is {path: text}
SCENARIOS = {
    # --- planted conflicts
    "order": ({"pkg/core.py": swap(CORE, "def scale(value: int, factor: int) -> int:", "def scale(factor: int, value: int) -> int:")},
              {"pkg/app.py": APP + "\n\ndef twice(x: int) -> int:\n    return scale(x, 2)\n"}),
    "constant": ({"pkg/core.py": swap(CORE, "LIMIT = 10", "LIMIT = 0")},
                 {"pkg/core.py": CORE + "\n\ndef wrap(n: int) -> int:\n    return n % LIMIT\n", "pkg/app.py": APP + "\n\ndef cap2(n: int) -> int:\n    return max(n, LIMIT)\n"}),
    "write": ({"pkg/core.py": swap(CORE, "    s = 0\n    n = len(xs)\n", "    s = 1\n    n = len(xs)\n")},
              {"pkg/core.py": swap(CORE, "    if done:\n        s += 0\n", "    if done:\n        s += 2\n")}),
    "precondition": ({"pkg/core.py": swap(CORE, "    if b == 0:\n        return 0\n    return a // b", "    return a // b")},
                     {"pkg/app.py": APP + "\n\ndef none(a: int) -> int:\n    return ratio(a, 0)\n"}),
    "result": ({"pkg/core.py": swap(CORE, "    return [x, x]", "    return [x]")},
               {"pkg/core.py": CORE + "\n\ndef second(x):\n    return helper(x)[1]\n"}),
    "unresolved": ({"pkg/core.py": swap(CORE, "    def size(self):", "    def size(self, deep):")},
                   {"pkg/app.py": swap(swap(APP, "    return obj.size()", "    return obj.size() + 1"), "    return getattr(obj, name)()", "    return getattr(obj, name)() or None")}),
    # --- planted non-conflicts
    "body": ({"pkg/core.py": swap(CORE, "    return value * factor", "    return factor * value")},
             {"pkg/app.py": APP + "\n\ndef twice(x: int) -> int:\n    return scale(x, 2)\n"}),
    "moved": ({"pkg/core.py": swap(swap(CORE, "def first(xs: list):\n    if not xs:\n        return None\n    return xs[0]\n\n\n", ""), "class Box:",
                                   "def first(xs: list):\n    # moved, and commented\n    if not xs:\n        return None\n\n    return xs[0]\n\n\nclass Box:")},
              {"pkg/core.py": swap(CORE, "    return n % LIMIT", "    return n % LIMIT + 1")}),
    "same": ({"pkg/core.py": swap(CORE, "    return n % LIMIT", "    return n % LIMIT + 1")},
             {"pkg/core.py": swap(CORE, "    return n % LIMIT", "    return n % LIMIT + 1"), "pkg/app.py": APP + "\n\ndef other(n):\n    return n\n"}),
}

FAULTS = '''
from app import collide, context, gitio, multi

@fault_of
def write_by_text():                     # "written" decided by the bytes of a function's lines, not by its tree
    def bad(old, new):
        out, fo, fn = {}, old.functions, new.functions
        for fid in fo.keys() | fn.keys():
            a, b = fo.get(fid), fn.get(fid)
            if a is None or b is None:
                out[fid] = {"change": "added" if a is None else "removed"}
            elif a["anchor"] != b["anchor"] or a["line"] != b["line"]:
                out[fid] = {"change": "changed", "tree_changed": True, "code_changed": True}
        return out
    collide.fn_changes = bad

@fault_of
def body_is_interface():                 # every change of a body counts as a change of the interface
    real = collide.item_changes
    def bad(old, new):
        out = real(old, new)
        for fid, c in collide.fn_changes(old, new).items():
            fr = new.functions.get(fid)
            if c["change"] == "changed" and fr and fr.get("item") and fr["item"] not in out:
                it = new.items[fr["item"]]
                out[fr["item"]] = {"kind": it["kind"], "change": ["body"], "path": it["path"], "line": it["line"], "old": "0", "new": "1"}
        return out
    collide.item_changes = bad

@fault_of
def cannot_tell_is_no_conflict():        # an edge that is not resolved is dropped
    real = collide.edge
    def bad(state, fid, iid, mod=None):
        got = real(state, fid, iid, mod)
        return None if got and got[0] == "cannot tell" else got
    collide.edge = bad

@fault_of
def claims_ignored():                    # claims of others are not compared
    collide.collisions = lambda mine, others, state: []
    real = collide.load_claims
    multi.cmd_guard.__globals__["collide"].load_claims = lambda repo, refs=True, limit=64: ({}, [])

@fault_of
def nothing_rechecked():                 # the old result is kept for a function whose key changed
    collide.compare_sites = lambda old, new: {"worse": [], "better": [], "moved": [], "same": len(new), "new": [], "gone": 0}

@fault_of
def precondition_assumed():              # a moved precondition counts as met at every call
    context.holds = lambda precondition, env: True

@fault_of
def checks_out():                        # the merge is made in the working tree
    real = gitio.Repo.merged
    def bad(self, base, a, b, cache, label="the merge result"):
        self.git.run("checkout", "-q", a, "--", ".")
        return real(self, base, a, b, cache, label)
    gitio.Repo.merged = bad

@fault_of
def reads_by_name_only():                # a read is recorded only for a call that the checker resolves
    real = context.Reads.of
    def bad(self, info, n, cls):
        got = real(self, info, n, cls)
        return {**got, "reads": {}, "members": []}
    context.Reads.of = bad

@fault_of
def claim_crlf():                        # a claim file written with the platform's line ends and its own path separator
    import json, os
    def bad(repo, c):
        d = collide.claim_dir(repo)
        os.makedirs(d, exist_ok=True)
        body = {k: v for k, v in c.items() if k != "seen_in"}
        body["targets"] = [{**t, "path": t["path"].replace("/", "\\\\")} for t in body["targets"]]
        with open(os.path.join(d, c["id"] + ".json"), "wb") as f:
            f.write(json.dumps(body, indent=1).replace("\\n", "\\r\\n").encode())
        return f"{gitio.CLAIMS}/{c['id']}.json"
    collide.write_claim = bad
'''


def git(cwd, *args, ok=True):
    p = subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
                       cwd=cwd, capture_output=True)
    assert not ok or p.returncode == 0, (args, p.stderr.decode("utf-8", "replace"))
    return p


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def put(repo, files):
    for rel, text in files.items():
        write(os.path.join(repo, *rel.split("/")), text)


def new_repo(where, files=FILES):
    put(where, files)
    git(where, "init", "-q", "-b", "main", ".")
    git(where, "config", "core.autocrlf", "false")
    git(where, "add", "-A")
    git(where, "commit", "-q", "-m", "base")
    return git(where, "rev-parse", "HEAD").stdout.decode().strip()


def branch(repo, name, edits, base="main"):
    git(repo, "checkout", "-q", "-b", name, base)
    put(repo, edits)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    git(repo, "checkout", "-q", "main")
    return git(repo, "rev-parse", name).stdout.decode().strip()


def make(work):
    """The repositories of these tests, below `work`. Returns {"merge": path, "env": the tool's environment}."""
    fx = {"merge": os.path.join(work, "fx", "team-merge"), "env": {"RTCHECK_CACHE_DIR": os.path.join(work, "fx", "deps-cache"), "RTCHECK_TEST_TIME": "2026-01-01T00:00:00Z"}}
    new_repo(fx["merge"])
    for name, (a, b) in SCENARIOS.items():
        branch(fx["merge"], f"a-{name}", a)
        branch(fx["merge"], f"b-{name}", b)
    fx["n"] = 0
    fx["work"] = work
    return fx


def fresh(fx):
    """A new copy of the base repository, for a check that writes into its working tree."""
    fx["n"] += 1
    where = os.path.join(fx["work"], "fx", f"team-{fx['n']}")
    new_repo(where)
    return where


def snapshot(repo):
    """Everything that a command which only reads must leave as it is: HEAD, the refs, the index, the status."""
    return [git(repo, *a).stdout for a in (("rev-parse", "HEAD"), ("for-each-ref",), ("ls-files", "-s"), ("status", "--porcelain", "--untracked-files=all"), ("stash", "list"))]


def names(rows, key="reader"):
    return sorted(f"{(r[key] if key else r)['path']}::{(r[key] if key else r)['name']}" for r in rows)


# ---------------------------------------------------------------- merge-check

def check_merge(t, fx):
    out, repo, env = [], fx["merge"], fx["env"]
    before = snapshot(repo)

    def run(name, *more):
        code, doc = t.json(["merge-check", "main", f"a-{name}", f"b-{name}", *more], cwd=repo, env=env)
        if doc.get("command") != "merge-check":
            raise AssertionError(f"{name}: {doc}")
        return code, doc, doc["summary"]

    code, doc, s = run("order")
    deps = doc["dependency_conflicts"]
    if not (s["dependency"] == 1 and deps[0]["interface"] == "pkg.core:scale" and deps[0]["change"] == ["parameter order"] and names(deps) == ["pkg/app.py::twice"]
            and deps[0]["changed_by"] == "a" and deps[0]["text_merge"].startswith("clean") and s["dependency_git_clean"] == 1):
        out.append(f"order: A swaps scale's parameters, B adds a caller: expected one dependency conflict that git's merge does not show, got {s} {deps[:1]}")
    if not doc["text_merge"]["clean"] or s["write"] or code != 0:
        out.append(f"order: git merges it cleanly and nothing was written twice; exit 0 without --fail-on: {doc['text_merge']}, {s}, exit {code}")
    code, _, _ = run("order", "--fail-on", "conflict")
    if code != 1:
        out.append(f"order with --fail-on conflict: exit {code}, expected 1")

    code, doc, s = run("constant")
    deps = doc["dependency_conflicts"]
    if not ({d["interface"] for d in deps} == {"pkg.core:LIMIT"} and set(names(deps)) == {"pkg/core.py::wrap", "pkg/app.py::cap2"} and all(d["change"] == ["value"] for d in deps)):
        out.append(f"constant: A changes LIMIT, B adds two readers: expected two dependency conflicts on pkg.core:LIMIT, got {[(d['interface'], d['reader']) for d in deps]}")
    worse = doc["semantic"]["worse"]
    if not (doc["semantic"]["state"] == "checked" and [(w["name"], w["old"], w["new"], w["compared_with"]) for w in worse] == [("wrap", "planned", "unknown", "b")]):
        out.append(f"constant: `n % LIMIT` had a plan in B and has none in the merge result: expected one semantic conflict, got {worse}")
    rk = doc["semantic"]["recheck"]
    if not (rk and rk["functions"] == 1 and rk["of"] > 10 and [r["name"] for r in rk["names"]] == ["wrap"]):
        out.append(f"constant: exactly `wrap` has a new key in the merge result, got {rk}")

    code, doc, s = run("write")
    w = doc["write_conflicts"]
    if not (s["write"] == 1 and w[0]["name"] == "total" and w[0]["text_merge"].startswith("clean") and doc["text_merge"]["clean"] and s["write_git_clean"] == 1):
        out.append(f"write: both changed `total` in lines that git merges: expected one write conflict in a clean text merge, got {w}, {doc['text_merge']}")

    code, doc, s = run("precondition")
    calls = doc["semantic"]["call_sites"]
    if not (len(calls) == 1 and calls[0]["name"] == "none" and calls[0]["status"] == "violated" and calls[0]["callee"] == "pkg.core:ratio" and "b" in calls[0]["precondition"]):
        out.append(f"precondition: A removes the guard of ratio, B calls ratio(a, 0): expected one violated call site, got {calls}")
    if not any(d["interface"] == "pkg.core:ratio" for d in doc["dependency_conflicts"]) and not calls:
        out.append("precondition: nothing reported at all")

    code, doc, s = run("result")
    deps, worse = doc["dependency_conflicts"], doc["semantic"]["worse"]
    if not (len(deps) == 1 and deps[0]["interface"] == "pkg.core:helper" and deps[0]["change"][0].startswith("checked result") and names(deps) == ["pkg/core.py::second"]):
        out.append(f"result: A makes helper return one item, B adds `helper(x)[1]`: expected a dependency conflict on the checked result, got {deps}")
    if [(w_["name"], w_["old"], w_["new"]) for w_ in worse] != [("second", "planned", "unknown")]:
        out.append(f"result: `helper(x)[1]` had a plan in B and has none in the merge result, got {worse}")

    code, doc, s = run("unresolved")
    ct = doc["cannot_tell"]
    if not (s["dependency"] == 0 and {d["interface"] for d in ct} == {"pkg.core:Box.size"} and set(names(ct)) == {"pkg/app.py::through", "pkg/app.py::dyn"}):
        out.append(f"unresolved: A changes Box.size, B edits `obj.size()` and a getattr with a computed name: expected two `cannot tell` and no conflict, got {s}, {[(d['interface'], d['reader']['name'], d['how']) for d in ct]}")
    code, _, _ = run("unresolved", "--fail-on", "conflict")
    code2, _, _ = run("unresolved", "--fail-on", "cannot-tell")
    if (code, code2) != (0, 1):
        out.append(f"unresolved: --fail-on conflict must pass (0) and --fail-on cannot-tell must fail (1): {code}, {code2}")

    for name, why in (("body", "A changes a body and keeps the interface, B adds a caller"), ("moved", "A moves a function in its file, B edits another"),
                      ("same", "both make the same change")):
        code, doc, s = run(name, "--fail-on", "conflict", "--fail-on", "cannot-tell")
        if code != 0 or s["write"] or s["dependency"] or s["semantic"] or s["cannot_tell"] or s["semantic_state"] != "checked":
            out.append(f"{name}: {why}: nothing may be flagged, got exit {code}, {s}, {doc['write_conflicts'][:2]} {doc['dependency_conflicts'][:2]} {doc['cannot_tell'][:2]}")
        if name == "body" and s["recheck_set"] != 0:
            out.append(f"body: a body edit that keeps the interface leaves no key new in the merge result, recheck set {s['recheck_set']}")
        if name == "same" and doc["same_change_on_both_sides"] != 1:
            out.append(f"same: the function that both changed alike is counted as such: {doc['same_change_on_both_sides']}")
    code, doc = t.json(["merge-check", "a-order", "--into", "b-order"], cwd=repo, env=env)
    if doc.get("summary", {}).get("dependency") != 1 or doc["commits"]["base"] != before[0].decode().strip():
        out.append(f"--into: the merge base of the two branches is the base, and the conflict is found: {doc.get('summary')}, {doc.get('commits')}")
    code, doc = t.json(["merge-check", "main", "a-order"], cwd=repo, env=env)
    if code != 2 or doc.get("error", {}).get("kind") != "usage":
        out.append(f"two revisions are a usage error (2): exit {code}")
    if snapshot(repo) != before:
        out.append("merge-check changed HEAD, a ref, the index or the working tree")
    if "limits" not in doc and not all(k in t.json(["merge-check", "main", "a-body", "b-body"], cwd=repo, env=env)[1].get("limits", {}) for k in ("sees", "does_not_see", "no_conflict_means")):
        out.append("merge-check: the limits are not in the document")
    code, text, _ = t.raw(["merge-check", "--help"], cwd=repo, env=env)
    if b"does not see" not in text or b"cannot tell" not in text:
        out.append("merge-check --help does not print the limits")
    return out


# ---------------------------------------------------------------- impact, deps, check --project

def check_impact(t, fx):
    out, env = [], fx["env"]
    repo = fresh(fx)
    put(repo, SCENARIOS["order"][0])
    before = snapshot(repo)
    code, doc = t.json(["impact"], cwd=repo, env=env)
    if doc.get("command") != "impact":
        return [f"impact: {doc}"]
    w = [(r["name"], r["change"], r["interface"]) for r in doc["written"]]
    if w != [("scale", "changed", ["parameter order"])]:
        out.append(f"impact: one function written, with its interface change by kind: {w}")
    face = doc["interfaces"]
    if not (len(face) == 1 and face[0]["interface"] == "pkg.core:scale" and [(r["name"], r["written_in_this_change"]) for r in face[0]["readers"]] == [("run", False)]):
        out.append(f"impact: the changed interface and its reader that was not written: {face}")
    inv = [(r["name"]) for r in doc["invalidated"]]
    if inv != ["run"] or doc["rechecked"]["functions"] != 2 or doc["summary"]["readers_to_update"] != 1:
        out.append(f"impact: `run` calls scale, so its key changed and it is rechecked: invalidated {inv}, rechecked {doc['rechecked']['functions']}")
    code, _ = t.json(["impact", "--fail-on", "readers"], cwd=repo, env=env)
    if code != 1:
        out.append(f"impact --fail-on readers: exit {code}, expected 1")
    code, doc = t.json(["impact", "--staged"], cwd=repo, env=env)
    if doc["written"] or doc["change"]["mode"] != "staged":
        out.append(f"impact --staged with nothing staged: {doc['written']}")
    # a result made shorter: a plan elsewhere is lost. Guards removed: conditions move to the callers, and a call with a constant breaks one
    core = swap(swap(CORE, "    if not xs:\n        return None\n    return xs[0]", "    return xs[0]"), "    if b == 0:\n        return 0\n    return a // b", "    return a // b")
    put(repo, {"pkg/core.py": swap(core, "    return [x, x]", "    return [x]"),
               "pkg/app.py": APP + "\n\ndef none(a: int) -> int:\n    return ratio(a, 0)\n"})
    code, doc = t.json(["impact", "--fail-on", "worse"], cwd=repo, env=env)
    r = doc["rechecked"]
    if not (code == 1 and [(x["name"], x["old"], x["new"]) for x in r["worse"]] == [("uses_helper", "planned", "unknown")]):
        out.append(f"impact: helper gives one item now, so `helper(x)[1]` in a function that was not written got worse: exit {code}, {r['worse']}")
    if not (sorted(x["name"] for x in r["moved_to_caller"]) == ["first", "ratio"] and [(c["name"], c["status"]) for c in doc["call_sites"] if c["status"] == "violated"] == [("none", "violated")]):
        out.append(f"impact: ratio now moves `b != 0` to its callers, and ratio(a, 0) violates it: {r['moved_to_caller']}, {doc['call_sites']}")
    shown = [(c["name"], c["status"]) for c in doc["call_sites"]]
    if ("share", "not shown") not in shown:
        out.append(f"impact: share(a, b) passes a variable, so the precondition is `not shown` there: {shown}")
    # layout only: nothing is written
    put(repo, {"pkg/core.py": CORE.replace("def scale(value: int, factor: int) -> int:\n", "def scale(value: int,\n          factor: int) -> int:  # the same\n\n"), "pkg/app.py": APP})
    code, doc = t.json(["impact"], cwd=repo, env=env)
    if doc["written"] or doc["interfaces"] or doc["invalidated"]:
        out.append(f"impact: a change of layout and comments writes nothing: {doc['written']}")
    # a file that does not parse is said, not skipped in silence
    put(repo, {"pkg/core.py": CORE, "pkg/broken.py": "def f(:\n"})
    code, doc = t.json(["impact"], cwd=repo, env=env)
    if doc["project"]["new"]["files_not_parsed"] != ["pkg/broken.py"]:
        out.append(f"impact: a file that does not parse must be listed: {doc['project']['new']}")
    os.remove(os.path.join(repo, "pkg", "broken.py"))
    if snapshot(repo) != before[:3] + snapshot(repo)[3:]:
        out.append("impact changed HEAD, a ref or the index")
    return out


def check_deps(t, fx):
    out, env = [], fx["env"]
    repo = fx["merge"]
    code, doc = t.json(["deps", "pkg/core.py::scale"], cwd=repo, env=env)
    if doc.get("command") != "deps":
        return [f"deps: {doc}"]
    rb = doc["read_by"]
    if [(r["path"], r["name"]) for r in rb["resolved"]] != [("pkg/app.py", "run")]:
        out.append(f"deps: scale is read by run: {rb}")
    h = doc["function"]["hashes"]
    if not all(h.get(k) and len(h[k]) >= 16 for k in ("core_tree", "own_tree", "code", "signature", "checked_interface", "key")):
        out.append(f"deps: every hash of the function is given: {h}")
    code, doc = t.json(["deps", "app.py::boxed"], cwd=os.path.join(repo, "pkg"), env=env)
    reads = doc.get("reads") or {}
    got = {r["item"]: r["how"] for r in reads.get("items", ())}
    if not (got.get("pkg.core:Box") == "name" and got.get("pkg.core:Box.__init__") == "constructor" and "size" in reads["not_resolved"]["members"]):
        out.append(f"deps: Box(xs).size() reads the class and its __init__, and `.size` is not resolved: {got}, {reads.get('not_resolved')}")
    if not any(g["module"] == "pkg.core" for g in reads.get("gateways", ())):
        out.append(f"deps: the gateway of the module that is read from: {reads.get('gateways')}")
    code, doc = t.json(["deps", "pkg/app.py::cap"], cwd=repo, env=env)
    reads = doc.get("reads") or {}
    if [r["item"] for r in reads.get("constants", ())] != ["pkg.core:LIMIT"] or [r["item"] for r in reads.get("imports", ())] != ["pkg.app:LIMIT"]:
        out.append(f"deps: cap reads the constant LIMIT of pkg.core through its import: {reads.get('constants')}, {reads.get('imports')}")
    code, doc = t.json(["deps", "pkg/app.py::dyn"], cwd=repo, env=env)
    if "getattr with a computed name" not in ((doc.get("reads") or {}).get("not_resolved") or {}).get("dynamic", ()):
        out.append("deps: a getattr with a computed name must be listed as dynamic")
    code, doc = t.json(["deps", "pkg/core.py::Box.size"], cwd=repo, env=env)
    ct = [(r["name"]) for r in doc["read_by"]["cannot_tell"]]
    if sorted(ct) != ["boxed", "dyn", "through"]:
        out.append(f"deps: who may read Box.size through an unresolved receiver is `cannot tell`: {ct}")
    code, doc = t.json(["deps", "pkg/core.py::nope"], cwd=repo, env=env)
    if code != 2:
        out.append(f"deps of a function that is not there: exit {code}, expected 2")
    # the same answers from the cache and without it
    a = t.json(["deps", "pkg/core.py::uses_helper"], cwd=repo, env=env)[1]
    b = t.json(["deps", "pkg/core.py::uses_helper", "--no-cache"], cwd=repo, env=env)[1]
    for d in (a, b):
        d.pop("cache", None)
        d.get("context", {}).pop("from_cache", None)
    if a != b or not a.get("reads", {}).get("calls"):
        out.append("deps: with and without the cache the documents differ, or the resolved call of helper is missing")
    return out


def check_project(t, fx):
    out, env = [], fx["env"]
    repo = fx["merge"]
    code, alone = t.json(["check", "pkg/core.py"], cwd=repo, env=env)
    code, proj = t.json(["check", "pkg/core.py", "--project"], cwd=repo, env=env)
    fa = {f["name"]: f for f in alone["files"][0]["functions"]}
    fp = {f["name"]: f for f in proj["files"][0]["functions"]}
    if alone["header"]["context"] != {"mode": "module"} or any(f["context"] != {"mode": "module"} for f in fa.values()):
        out.append("check: without --project every function says `module`")
    if proj["header"]["context"].get("mode") != "project" or proj["header"]["context"].get("typeshed") is not None:
        out.append(f"check --project: the header says the context: {proj['header']['context']}")
    u = fp["uses_helper"]
    if not (u["context"]["mode"] == "project" and [i["unit"] for i in u["context"]["interfaces_used"]] == ["pkg.core:helper"]
            and fa["uses_helper"]["sites"][0]["status"] == "unknown" and u["sites"][0]["status"] == "planned"):
        out.append(f"check --project: `helper(x)[1]` is unknown alone and planned with helper's interface: {fa['uses_helper']['sites'][0]['status']}, {u['sites'][0]['status']}, {u['context']}")
    if [f["hash"] for f in fa.values()] != [f["hash"] for f in fp.values()]:
        out.append("check --project: the hashes (the index's keys) must be those of the function alone in its module")
    code, doc = t.json(["check", "pkg/core.py", "--typeshed", "nowhere"], cwd=repo, env=env)
    if code != 2:
        out.append(f"--typeshed without --project is a usage error: exit {code}")
    code, doc = t.json(["check", "pkg/core.py", "--project", "--typeshed", os.path.join(repo, "pkg")], cwd=repo, env=env)
    if code != 2:
        out.append(f"--typeshed with a folder that is no typeshed is a usage error: exit {code}")
    return out


# ---------------------------------------------------------------- claims

def check_claims(t, fx):
    out = []
    repo = fresh(fx)
    env = fx["env"]
    alice, bob = {**env, "RTCHECK_AGENT": "alice"}, {**env, "RTCHECK_AGENT": "bob"}
    code, doc = t.json(["claim", "pkg/core.py::scale"], cwd=repo, env=env)
    if code != 2:
        out.append(f"claim without an agent label: exit {code}, expected 2")
    code, doc = t.json(["claim", "pkg/core.py::scale", "--interface", "changes", "--intent", "swap the parameters"], cwd=repo, env=alice)
    if code != 0 or not doc.get("claim", {}).get("written"):
        return [f"the first claim must be written: exit {code}, {doc}"]
    cid = doc["claim"]["id"]
    path = os.path.join(repo, ".rtcheck", "claims", cid + ".json")
    raw = open(path, "rb").read()
    c = json.loads(raw)
    head = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    if b"\r" in raw or b"\\\\" in raw or not raw.endswith(b"\n") or json.dumps(c, indent=1, sort_keys=True, ensure_ascii=True) + "\n" != raw.decode():
        out.append("a claim file is JSON with sorted keys, LF line ends and forward slashes, the same bytes on every platform")
    want = {"format": 1, "id": cid, "agent": "alice", "base": head, "interface": "changes", "intent": "swap the parameters", "created": "2026-01-01T00:00:00Z", "files": [], "given": ["pkg/core.py::scale"]}
    if {k: c.get(k) for k in want} != want or [(x["path"], x["function"], x.get("item")) for x in c["targets"]] != [("pkg/core.py", "scale", "pkg.core:scale")] \
            or not all(len(c["targets"][0][k]) == 64 for k in ("hash", "own")):
        out.append(f"the claim file's fields: {c}")
    if git(repo, "status", "--porcelain").stdout.decode().strip() != "?? .rtcheck/":
        out.append("claim writes one file and stages nothing unless --stage is given")
    code, doc = t.json(["claim", "pkg/core.py::scale"], cwd=repo, env=bob)
    kinds = [x["kind"] for x in doc.get("collisions", ())]
    if code != 1 or doc.get("claim", {}).get("written") or kinds != ["write"] or len(os.listdir(os.path.dirname(path))) != 1:
        out.append(f"a claim on a function that another agent claims is refused (exit 1) and not written: exit {code}, {kinds}")
    code, doc = t.json(["claim", "pkg/app.py::run", "--interface", "stays"], cwd=repo, env=bob)
    col = doc.get("collisions", [])
    if code != 1 or [x["kind"] for x in col] != ["dependency"] or col[0]["edges"][0]["reads"] != "pkg.core:scale" or col[0]["interface_changed_by"] != "alice":
        out.append(f"a claim on `run`, which reads the interface that alice will change, is refused: exit {code}, {col}")
    code, doc = t.json(["claim", "pkg/app.py::through", "pkg/core.py::first", "--stage"], cwd=repo, env=bob)
    if code != 0 or doc.get("collisions") or not doc["claim"]["staged"]:
        out.append(f"a claim on functions that nothing connects to alice's is written: exit {code}, {doc.get('collisions')}")
    bob_id = doc["claim"]["id"]
    code, doc = t.json(["claim", "pkg/app.py::run", "--force"], cwd=repo, env=bob)
    forced = doc.get("claim", {})
    if code != 0 or not forced.get("forced") or json.load(open(os.path.join(repo, ".rtcheck", "claims", forced["id"] + ".json")))["overrides"] != [cid]:
        out.append(f"--force writes the claim and records what it overrides: exit {code}, {forced}")
    code, doc = t.json(["release", forced["id"][:8], "--delete"], cwd=repo, env=bob)
    # a whole file, and a folder
    code, doc = t.json(["claim", "pkg/core.py"], cwd=repo, env={**env, "RTCHECK_AGENT": "carol"})
    kinds = sorted(x["kind"] for x in doc.get("collisions", ()))
    if code != 1 or kinds.count("write") != 2:
        out.append(f"a claim on a whole file collides with both claims that hold functions of it: exit {code}, {kinds}")
    # unspecified interface on the changer's side: a warning, not a refusal
    code, doc = t.json(["claim", "pkg/core.py::ratio"], cwd=repo, env={**env, "RTCHECK_AGENT": "carol"})
    code2, doc2 = t.json(["claim", "pkg/app.py::share"], cwd=repo, env={**env, "RTCHECK_AGENT": "dave"})
    if code != 0 or code2 != 0 or [x["kind"] for x in doc2.get("collisions", ())] != ["possible"]:
        out.append(f"a reader of an interface whose claim did not say whether it changes gets `possible`, and is written: {code}, {code2}, {doc2.get('collisions')}")
    code, doc = t.json(["claims"], cwd=repo, env=alice)
    rows = {r["id"]: r for r in doc.get("claims", ())}
    if not (len(rows) == 4 and rows[cid]["mine"] and not rows[bob_id]["mine"] and all(not r["stale"] for r in rows.values()) and doc["summary"]["collisions"] == 0):
        out.append(f"claims lists the four open claims, none stale: {doc.get('summary')}, {[(r['agent'], r['stale']) for r in rows.values()]}")
    # staleness: the claimed function changes in HEAD; and a claim whose base is on another branch
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "claims")
    put(repo, {"pkg/core.py": swap(CORE, "    return value * factor", "    return factor * value")})
    code, doc = t.json(["claims"], cwd=repo, env=alice)
    stale = {r["agent"]: r["stale"] for r in doc["claims"]}
    if not (len(stale["alice"]) == 1 and "working tree" in stale["alice"][0] and not stale["bob"]):
        out.append(f"a claimed function that differs in the working tree makes its claim stale, and no other: {stale}")
    git(repo, "commit", "-q", "-am", "scale changed")
    code, doc = t.json(["claims"], cwd=repo, env=alice)
    stale = {r["agent"]: r["stale"] for r in doc["claims"]}
    if not (len(stale["alice"]) == 1 and "HEAD" in stale["alice"][0]):
        out.append(f"a claimed function that changed in HEAD makes its claim stale: {stale}")
    git(repo, "checkout", "-q", "-b", "side", "HEAD~2")
    put(repo, {"notes.txt": "side\n"})
    git(repo, "commit", "-q", "-am", "side")
    code, doc = t.json(["claim", "pkg/core.py::bounded"], cwd=repo, env={**env, "RTCHECK_AGENT": "erin"})
    erin = doc.get("claim", {}).get("id")
    seen = doc.get("claims_read", {})
    if code != 0 or seen.get("active_of_others") != 4:
        out.append(f"on a branch without the claims, they are still read from the other branch: exit {code}, {seen}")
    code, doc = t.json(["claim", "pkg/core.py::scale", "--no-refs"], cwd=repo, env={**env, "RTCHECK_AGENT": "frank"})
    if code != 0:
        out.append(f"with --no-refs only the working tree's claims count: exit {code}")
    t.json(["release", "--all"], cwd=repo, env={**env, "RTCHECK_AGENT": "frank"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "erin")
    git(repo, "checkout", "-q", "main")
    code, doc = t.json(["claims"], cwd=repo, env=alice)
    rows = {r["agent"]: r for r in doc["claims"]}
    if "erin" not in rows or rows["erin"]["seen_in"] != ["side"] or not any("not an ancestor" in s for s in rows["erin"]["stale"]):
        out.append(f"a claim on another branch is seen from here, and its base is not an ancestor of HEAD: {rows.get('erin')}")
    # release: marked, kept as a file, and it overrules an open copy on another branch
    code, doc = t.json(["release", cid[:10]], cwd=repo, env=alice)
    kept = json.load(open(os.path.join(repo, ".rtcheck", "claims", cid + ".json")))
    if code != 0 or kept.get("released") != "2026-01-01T00:00:00Z" or [r["how"] for r in doc["released"]] != ["marked as released"]:
        out.append(f"release marks the claim and keeps its file: exit {code}, {doc.get('released')}")
    code, doc = t.json(["claims"], cwd=repo, env=alice)
    if any(r["agent"] == "alice" for r in doc["claims"]) or doc["summary"]["released"] < 1:
        out.append("a released claim is not listed without --all")
    code, doc = t.json(["claim", "pkg/core.py::scale"], cwd=repo, env=bob)
    if code != 0:
        out.append(f"after the release the function can be claimed: exit {code}, {doc.get('collisions')}")
    code, doc = t.json(["release", "ffffffff"], cwd=repo, env=bob)
    if code != 2:
        out.append(f"release of an id that is not there: exit {code}, expected 2")
    return out


# ---------------------------------------------------------------- guard and the hook

def check_guard(t, fx):
    out, env = [], fx["env"]
    repo = fresh(fx)
    alice, bob = {**env, "RTCHECK_AGENT": "alice"}, {**env, "RTCHECK_AGENT": "bob"}
    t.json(["claim", "pkg/core.py::scale", "pkg/app.py::share", "--interface", "stays"], cwd=repo, env=alice)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "claim")

    def guard(files, who=bob, more=()):
        put(repo, {"pkg/core.py": CORE, "pkg/app.py": APP, **files})
        git(repo, "add", "-A")
        code, doc = t.json(["guard", *more], cwd=repo, env=who)
        if doc.get("command") != "guard":
            raise AssertionError(str(doc))
        return code, doc, [r["kind"].split(":")[0] for r in doc["reasons"]]

    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    return n % LIMIT", "    return n % LIMIT + 1")})
    if code != 0 or kinds or not doc["ok"]:
        out.append(f"guard: a change that touches no claim and loses nothing passes: exit {code}, {doc['reasons']}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    return value * factor", "    return factor * value")})
    if code != 1 or kinds != ["write"] or doc["reasons"][0]["agent"] != "alice" or not doc["reasons"][0].get("do"):
        out.append(f"guard: writing a function that alice claims is blocked, with the reason and what to do: exit {code}, {doc['reasons']}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    return value * factor", "    return factor * value")}, who=alice)
    if code != 0:
        out.append(f"guard: alice writes her own claimed function: exit {code}, {doc['reasons']}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "def ratio(a: int, b: int) -> int:", "def ratio(b: int, a: int) -> int:")})
    if code != 1 or kinds != ["dependency"] or doc["reasons"][0]["edges"][0]["function"] != "pkg/app.py::share":
        out.append(f"guard: changing an interface that a function claimed by alice reads is blocked: exit {code}, {doc['reasons']}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    return [x, x]", "    return [x]")})
    if code != 1 or kinds != ["semantic"] or doc["reasons"][0]["sites"][0]["name"] != "uses_helper":
        out.append(f"guard: an obligation that had a plan and has none now is blocked: exit {code}, {doc['reasons']}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    def size(self):", "    def size(self, deep=False):")})
    if code != 0:
        out.append(f"guard: a change that claims cannot be shown to touch passes: exit {code}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    return n % LIMIT", "    return n % LIMIT + 1")}, who=env)
    if code != 0 or not any(w["kind"] == "no agent label" for w in doc["warnings"]):
        out.append(f"guard without an agent label says so: exit {code}, {doc['warnings']}")
    code, doc, kinds = guard({"pkg/core.py": swap(CORE, "    return value * factor", "    return factor * value")}, who=env, more=("--agent", "alice"))
    if code != 0:
        out.append(f"guard --agent alice: her own function: exit {code}")
    # the hook
    hook = os.path.join(repo, ".git", "hooks", "pre-commit")
    tool = t.pyz or os.path.join(fx["work"], "dist", "rtcheck.pyz")
    code, doc = t.json(["hook", "show", "--tool", tool], cwd=repo, env=env)
    if code != 0 or os.path.exists(hook) or "guard" not in doc["hook"]["text"]:
        out.append("hook show prints the hook and writes nothing")
    write(hook, "#!/bin/sh\nexit 0\n")
    code, doc = t.json(["hook", "install", "--tool", tool], cwd=repo, env=env)
    if code != 2 or open(hook).read() != "#!/bin/sh\nexit 0\n":
        out.append(f"hook install leaves a hook of somebody else alone (exit 2): exit {code}")
    code, doc = t.json(["hook", "uninstall"], cwd=repo, env=env)
    if code != 2 or not os.path.exists(hook):
        out.append(f"hook uninstall leaves a hook of somebody else alone (exit 2): exit {code}")
    os.remove(hook)
    code, doc = t.json(["hook", "install", "--tool", tool, "--agent", "bob"], cwd=repo, env=env)
    text = open(hook, "rb").read() if os.path.exists(hook) else b""
    if code != 0 or not text.startswith(b"#!/usr/bin/env python") or b"\r" in text or b"rtcheck-hook 1" not in text:
        out.append(f"hook install writes a Python file with LF line ends and its marker: exit {code}")
    try:
        compile(text, hook, "exec")
    except SyntaxError as e:
        out.append(f"the hook is not Python: {e}")
    put(repo, {"pkg/core.py": swap(CORE, "    return value * factor", "    return factor * value"), "pkg/app.py": APP})
    git(repo, "add", "-A")
    p = subprocess.run([sys.executable, hook], cwd=repo, env={**os.environ, **env}, capture_output=True)       # as git runs it, on every platform
    if p.returncode != 1 or b"BLOCKED" not in p.stdout:
        out.append(f"the hook blocks bob's commit of a function that alice claims: exit {p.returncode}, {p.stdout[-200:]!r} {p.stderr[-200:]!r}")
    if os.name == "posix":
        p = git(repo, "commit", "-q", "-m", "blocked", ok=False)
        if p.returncode == 0:
            out.append("a real `git commit` went through the installed hook")
        put(repo, {"pkg/core.py": swap(CORE, "    return n % LIMIT", "    return n % LIMIT + 1")})
        git(repo, "add", "-A")
        p = subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fine"],
                           cwd=repo, env={**os.environ, **env}, capture_output=True)
        if p.returncode != 0:
            out.append(f"a real `git commit` of a change that touches no claim is let through by the hook: {p.stderr[-300:]!r}")
    code, doc = t.json(["hook", "uninstall"], cwd=repo, env=env)
    if code != 0 or os.path.exists(hook):
        out.append("hook uninstall removes the hook that the tool wrote")
    return out


PLAN = [("agents, merge-check: planted conflicts are found, planted non-conflicts are not, nothing is checked out", check_merge,
         ["write_by_text", "body_is_interface", "cannot_tell_is_no_conflict", "nothing_rechecked", "precondition_assumed", "checks_out"]),
        ("agents, impact: what a change writes, the interfaces it changes, what must be rechecked and what got worse", check_impact, ["nothing_rechecked", "precondition_assumed"]),
        ("agents, deps: what a function reads and who reads it; the same with and without the cache", check_deps, ["reads_by_name_only"]),
        ("agents, check --project: each result says which context it came from", check_project, []),
        ("agents, claims: format, collisions, --force, staleness, other branches, release", check_claims, ["claims_ignored", "claim_crlf"]),
        ("agents, guard and hook: a commit is blocked for a claim of another, a read interface or a lost plan", check_guard, ["claims_ignored", "nothing_rechecked"])]
