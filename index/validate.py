"""The validation table: what a checker said about exactly one core tree, under exactly one context.

Key:   (hash of the tree, hash of its context, checker name, checker version)
Value: result (proved / not proved / not tried), proof hash, where the proof is, a note.

A validation is found by hash and nothing else. A fingerprint hit is a hint of where to look, never an answer
about validity: `lookup` takes a hash, and `checked` refuses any row whose hash is not the one asked for.
"""

import hashlib
import json
import os

from . import features as X

RESULTS = ("proved", "not proved", "not tried")


def context_hash(what):
    return hashlib.sha256(b"rattle-types/index/context-1\0" +
                          json.dumps(what, sort_keys=True, separators=(",", ":")).encode()).digest()


def lookup(store, h, context=None, checker=None):
    """Validations of exactly this code. With context and checker given, this is one key; without, all contexts
    stored for the hash. Never falls back to similar code."""
    return checked(h, [v for v in store.validations(h)
                       if (context is None or v["context"] == context) and (checker is None or v["checker"] == checker)])


def checked(h, rows):
    """The guard: an answer about validity must be about the hash that was asked for."""
    for v in rows:
        if v["hash"] != h:
            raise AssertionError("a validation for other code (hash %s) was returned for %s" % (v["hash"].hex()[:12], h.hex()[:12]))
    return rows


def _pyport_hashes(source):
    """pyport's own (interface, body) hashes, to make sure that the lock still describes this source. None if pyport
    cannot be loaded (it is being changed by other work), and then no rows are taken."""
    try:
        from pyport import lock as L
    except Exception:
        return None
    return {n: (e["interface"], e["body"]) for n, e in L.functions(source).items()}


def from_lock(path, base):
    """Rows from a pyport lock file written by `lock prove`. Only functions whose pyport hashes still match the
    source are taken. The lock is not re-checked: whoever can edit it can write 'proved' (DESIGN.md section 7)."""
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
        defs = dict(X.functions(X.parse(src)))
        now = _pyport_hashes(src)
        if now is None:
            raise SystemExit("pyport could not be loaded, so the lock cannot be matched to the source; no rows taken")
        for name, e in sorted(entries.items()):
            if name not in defs or now.get(name) != (e["interface"], e["body"]):
                continue                                   # the source changed since: the lock says nothing about it
            what = {"language": lock["versions"].get("language"), "language version": lock["versions"].get("language version"),
                    "tools": {k: v for k, v in sorted(lock["versions"].items()) if k not in ("language", "language version")},
                    "callees": {g: entries[g]["interface"] for g in e["calls"] if g in entries and g != name},
                    "assumes": e["assumes"]}
            ctx = context_hash(what)
            contexts[ctx] = {**what, "pyport interface": e["interface"], "pyport body": e["body"]}
            obl = e.get("obligations")
            if obl is None or not prover:
                result, proof, note = "not tried", None, "in the lock, never proved"
            else:
                result = "proved" if e["result"] in ("proved", "no obligations") else "not proved"
                proofs = sorted(o["proof"] for o in obl if o.get("proof"))
                proof = hashlib.sha256("\n".join(proofs).encode()).hexdigest() if proofs else None
                note = "%s; %d obligations: %s" % (e["result"], len(obl), ", ".join(o["result"] for o in obl) or "none")
            rows.append({"hash": X.exact_hash(defs[name]), "context": ctx, "checker": "antt",
                         "checker_version": prover or "none", "result": result, "proof_hash": proof,
                         "proof_at": f"{os.path.basename(path)}: theorems in AnTT's cache, not kept with the index",
                         "note": f"from lock {os.path.basename(path)} ({fname}:{name}), not re-checked; {note}"})
    return rows, contexts


def test_rows(recs, n=3):
    """Clearly marked rows for tests only: they are not validations of anything."""
    rows, contexts = [], {}
    what = {"TEST": "test row, not a real context"}
    ctx = context_hash(what)
    contexts[ctx] = what
    for r in recs[:n]:
        rows.append({"hash": r["hash"], "context": ctx, "checker": "TEST-ONLY", "checker_version": "0",
                     "result": "proved", "proof_hash": None, "proof_at": None, "note": "TEST ROW: not a validation"})
    return rows, contexts
