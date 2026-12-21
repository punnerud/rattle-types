"""The validation table: what a checker said about exactly one checking tree, under exactly one context.

Key:   (core-tree hash, hash of its context, checker name, checker version)
Value: result, proof hash, where the proof is, a note, and `detail`: every obligation with its result (proved,
       moved, unknown, ...) and the grade of the assumptions that the result rests on:

         none      no assumption
         declared  only declared or stated ones (annotations, stubs, the stated assumptions of the checker)
         guessed   at least one that nobody wrote: a kind guessed from use, and the like (shared/assume.py)

A validation is found by the core-tree hash and nothing else. A fingerprint hit is a hint of where to look, and a
hash over Python's raw ast is another key altogether: `lookup` takes a core-tree hash, and `checked` refuses a row
whose hash is not the one asked for, a row that is not keyed on the core tree, and a row that does not say under
which grade of assumption each of its results holds.

The index holds no source text. An obligation is named by its kind, its number among the function's sites and its
line counted from the function's first line; the texts of its assumptions (which quote names of the code) are kept
as one SHA-256, and their classes in full.
"""

import hashlib
import json
import os

from shared import assume as A

from . import coretree as C

KEYED = "core-tree " + C.TREE_FORMAT
GRADES = ("none", "declared", "guessed")
SETTLED = ("proved", "moved")                 # results that say something holds, and so must say under what
DECLARED = A.WRITTEN | A.STATED | {"stated"}  # "stated": what a milestone A lock lists for a function (trusted builtins)


def grade(classes):
    """none, declared or guessed. A class that is not known counts as guessed (as shared.assume.grade)."""
    classes = set(classes)
    return "none" if not classes else "declared" if classes <= DECLARED else "guessed"


def worst(grades):
    return max(grades, key=GRADES.index, default="none")


def context_hash(what):
    return hashlib.sha256(b"rattle-types/index/context-1\0" +
                          json.dumps(what, sort_keys=True, separators=(",", ":")).encode()).digest()


def reuse_key(core, language, version, tools):
    """The key under which a result about a tree may be reused, as shared.hashing.reuse_key builds it: the tree's
    hash, the language with its version, and the version of the tools and rules. The interfaces of callees are in
    the context, where the source of the rows gives them."""
    text = repr([core.hex(), language, version, [tools]])
    return hashlib.sha256(f"{C.TREE_FORMAT}\0{text}".encode()).hexdigest()


def lookup(store, h, context=None, checker=None):
    """Validations of exactly this checking tree. With context and checker given, this is one key; without, all
    contexts stored for the hash. Never falls back to similar code or to another hash."""
    return checked(h, [v for v in store.validations(h)
                       if (context is None or v["context"] == context) and (checker is None or v["checker"] == checker)])


def checked(h, rows):
    """The guard: an answer about validity must be about the hash that was asked for, keyed on the core tree, and
    must say the grade of assumption of every result."""
    for v in rows:
        if v["hash"] != h:
            raise AssertionError("a validation for other code (hash %s) was returned for %s" % (v["hash"].hex()[:12], h.hex()[:12]))
        d = v.get("detail") or {}
        if d.get("keyed") != KEYED:
            raise AssertionError("a validation that is not keyed on the core tree (%r) was returned" % d.get("keyed"))
        if d.get("grade") not in GRADES:
            raise AssertionError("a validation without the grade of its assumptions was returned")
        obs = d.get("obligations")
        if obs is None:
            raise AssertionError("a validation without its obligations was returned")
        for o in obs:
            if o.get("result") in SETTLED and (o.get("grade") not in GRADES or "classes" not in o or grade(o["classes"]) != o["grade"]):
                raise AssertionError("an obligation is %s without the class of its assumptions" % o.get("result"))
        if d["grade"] != worst([o["grade"] for o in obs if o["result"] in SETTLED] + [grade(d.get("classes", ()))]):
            raise AssertionError("the grade of a validation is not the worst grade of its results")
    return rows


def obligation(number, o, line=None):
    """One obligation as the index keeps it. o: a site of the survey or an obligation of a lock."""
    assumes = [list(a) for a in o.get("assumes") or []]
    classes = sorted({a[0] for a in assumes})
    out = {"n": number, "kind": o["kind"], "result": o["result"], "grade": grade(classes), "classes": classes,
           "assumes_sha256": hashlib.sha256(json.dumps(assumes, sort_keys=True).encode()).hexdigest() if assumes else None,
           "proof": o.get("proof")}
    if line is not None:
        out["line"] = line
    return out


def detail(obs, classes=()):
    """The detail of a row: its obligations, their counts, and the worst grade among the settled ones.
    classes: assumption classes of the function as a whole (a lock's own list)."""
    counts = {}
    for o in obs:
        counts[o["result"]] = counts.get(o["result"], 0) + 1
    by = {g: sum(o["grade"] == g for o in obs if o["result"] in SETTLED) for g in GRADES}
    return {"keyed": KEYED, "obligations": obs, "counts": counts, "settled_by_grade": by, "classes": sorted(classes),
            "grade": worst([o["grade"] for o in obs if o["result"] in SETTLED] + [grade(classes)])}


def verdict(obs):
    """proved: every obligation that there is was proved. no obligations: no site has one. Else not proved."""
    real = [o for o in obs if o["result"] != "none"]
    if not real:
        return "no obligations"
    return "proved" if all(o["result"] == "proved" for o in real) else "not proved"


def says(v):
    """One line on what a row validates and under which assumptions. A guessed assumption is always named."""
    d = v["detail"]
    c = d["counts"]
    parts = [f"{c[k]} {k}" for k in ("proved", "moved", "refuted", "unknown", "not tried") if c.get(k)]
    if c.get("none"):
        parts.append(f"{c['none']} sites without an obligation")
    by = d["settled_by_grade"]
    under = [f"{by[g]} {text}" for g, text in (("none", "with no assumption"), ("declared", "under declared or stated assumptions only"),
                                                ("guessed", "under GUESSED assumptions")) if by.get(g)]
    line = f"{v['result']}: {', '.join(parts) or 'nothing to prove'}"
    if under:
        line += "; of the proved or moved: " + ", ".join(under)
    if d["grade"] == "guessed":
        cls = sorted({x for o in d["obligations"] if o["result"] in SETTLED and o["grade"] == "guessed" for x in o["classes"]} |
                     (set(d["classes"]) if grade(d["classes"]) == "guessed" else set()))
        line += f". GUESSED ASSUMPTIONS ({', '.join(cls)}): nobody wrote them, so these results are not unconditional"
    elif d["classes"]:
        line += f"; the function as a whole rests on {len(d['classes'])} stated assumption class(es)"
    return line


def _pyport_hashes(source):
    """pyport's own (interface, body) hashes, to make sure that the lock still describes this source. None if pyport
    cannot be loaded (it is being changed by other work), and then no rows are taken."""
    try:
        from pyport import lock as L
    except Exception:
        return None
    return {n: (e["interface"], e["body"]) for n, e in L.functions(source).items()}


def from_lock(path, base):
    """Rows from a pyport lock file written by `lock prove`, keyed on the core tree of the function as the source
    has it now. Only functions whose pyport hashes still match the source are taken. The lock is not re-checked:
    whoever can edit it can write 'proved' (DESIGN.md section 7)."""
    with open(path, encoding="utf-8") as f:
        lock = json.load(f)
    prover = lock.get("prover")
    rows, contexts = [], {}
    for fname, entries in sorted(lock["files"].items()):
        try:
            with open(os.path.join(base, fname), "rb") as f:
                src = f.read()
        except FileNotFoundError:
            continue
        defs = {d["qualname"]: d for d in C.describe(src)[0]}
        now = _pyport_hashes(src)
        if now is None:
            raise SystemExit("pyport could not be loaded, so the lock cannot be matched to the source; no rows taken")
        for name, e in sorted(entries.items()):
            if name not in defs or now.get(name) != (e["interface"], e["body"]):
                continue                                   # the source changed since: the lock says nothing about it
            tools = {k: v for k, v in sorted(lock["versions"].items()) if k not in ("language", "language version")}
            what = {"language": lock["versions"].get("language"), "language version": lock["versions"].get("language version"),
                    "tools": tools, "callees": {g: entries[g]["interface"] for g in e["calls"] if g in entries and g != name},
                    "assumes": e["assumes"]}
            ctx = context_hash(what)
            contexts[ctx] = {**what, "pyport interface": e["interface"], "pyport body": e["body"]}
            obl = e.get("obligations")
            obs = [obligation(k, o) for k, o in enumerate(obl or [])]
            if obl is None or not prover:
                result, proof, note = "not tried", None, "in the lock, never proved"
            else:
                result = "proved" if e["result"] in ("proved", "no obligations") else "not proved"
                proofs = sorted(o["proof"] for o in obl if o.get("proof"))
                proof = hashlib.sha256("\n".join(proofs).encode()).hexdigest() if proofs else None
                note = "%s; %d obligations: %s" % (e["result"], len(obl), ", ".join(o["result"] for o in obl) or "none")
            d = detail(obs, ["stated"] if e["assumes"] else [])
            d["key"] = reuse_key(defs[name]["hash"], what["language"], what["language version"], json.dumps(tools, sort_keys=True))
            rows.append({"hash": defs[name]["hash"], "context": ctx, "checker": "antt",
                         "checker_version": prover or "none", "result": result, "proof_hash": proof,
                         "proof_at": f"{os.path.basename(path)}: theorems in AnTT's cache, not kept with the index",
                         "note": f"from lock {os.path.basename(path)} ({fname}:{name}), not re-checked; {note}", "detail": d})
    return rows, contexts


def survey_text_hash(lines, fn):
    """The SHA-256 that survey/sample.py took of a function's text (its lines, dedented), to tell whether the
    source is still the one that the survey ran on."""
    import textwrap
    first = min([fn.lineno] + [d.lineno for d in fn.decorator_list])
    return hashlib.sha256(textwrap.dedent("\n".join(lines[first - 1:fn.end_lineno]) + "\n").encode()).hexdigest()


def from_survey(results, sample, root):
    """Rows from the survey's real checking results (survey/sample-results-C.jsonl): one per function of the frozen
    sample, with every site's result and the classes of its assumptions. A row is taken only if the function's
    text under `root` still has the SHA-256 that the sample file recorded, so the result is about this code.

    Returns (rows, contexts, skipped). The results are not re-checked here; the proofs are not kept.

    What the context can and cannot say: the survey checked each function inside the whole standard library as one
    project, with annotations and typeshed's stubs. Its rows name the units that the function called, not their
    interface hashes. So the context names the project and the stubs; it does not pin every callee's interface."""
    with open(sample, encoding="utf-8") as f:
        s = json.load(f)
    want = {e["name"]: e for e in s["sample"] + s.get("development", [])}
    rows, contexts, skipped, cache = [], {}, [], {}
    with open(results, encoding="utf-8") as f:
        got = [json.loads(line) for line in f if line.strip()]
    for r in got:
        w = want.get(r["name"])
        mod, _, qual = r["name"].partition(":")
        qual = qual.split("@")[0]
        if w is None:
            skipped.append(f"{r['name']}: not in the sample file")
            continue
        if mod not in cache:
            cache[mod] = None
            for rel in (mod.replace(".", "/") + ".py", mod.replace(".", "/") + "/__init__.py"):
                p = os.path.join(root, rel)
                if os.path.exists(p):
                    with open(p, "rb") as fh:
                        src = fh.read()
                    cache[mod] = rel, C.describe(src)[0], src.decode("utf-8", "replace").split("\n")
                    break
        if cache[mod] is None:
            skipped.append(f"{r['name']}: no file for the module")
            continue
        rel, ds, lines = cache[mod]
        d = next((d for d in ds if d["def"].lineno == w["line"] and d["qualname"].rstrip("'") == qual), None)
        if d is None or survey_text_hash(lines, d["def"]) != w["sha256"]:
            skipped.append(f"{r['name']}: the source is not the text that the survey ran on")
            continue
        what = {"language": "python", "language version": s["python"], "tools": r["tools"],
                "project": f"the standard library of CPython {s['python']}, read as one project (pyport.project.Modules)",
                "declarations": "annotations and typeshed's stubs, as survey/SAMPLE-C.txt records them",
                "calls": r.get("calls", []), "callee interfaces": "not recorded by the survey"}
        ctx = context_hash(what)
        contexts[ctx] = what
        obs = [obligation(k, o, o["line"] - d["line"]) for k, o in enumerate(r["sites"])]
        det = detail(obs)
        det["key"] = reuse_key(d["hash"], "python", s["python"], r["tools"])
        proofs = sorted(o["proof"] for o in obs if o["proof"])
        rows.append({"hash": d["hash"], "context": ctx, "checker": "rattle-types checker with AnTT",
                     "checker_version": r["tools"], "result": verdict(obs),
                     "proof_hash": hashlib.sha256("\n".join(proofs).encode()).hexdigest() if proofs else None,
                     "proof_at": "theorems in AnTT's cache of the survey run, not kept with the index",
                     "note": f"from {os.path.basename(results)} ({r['name']}, {rel}), not re-checked", "detail": det})
    return rows, contexts, skipped


def test_rows(recs, n=3):
    """Clearly marked rows for tests only: they are not validations of anything."""
    rows, contexts = [], {}
    what = {"TEST": "test row, not a real context"}
    ctx = context_hash(what)
    contexts[ctx] = what
    for r in recs[:n]:
        rows.append({"hash": r["hash"], "context": ctx, "checker": "TEST-ONLY", "checker_version": "0",
                     "result": "proved", "proof_hash": None, "proof_at": None, "note": "TEST ROW: not a validation",
                     "detail": detail([])})
    return rows, contexts
