"""merge-check for Go: do two changes of one base collide, and does what was checked on each side still hold in the merge?

The reader (goport/gosrc/facts.go) gives every declaration of the base, of both sides and of the merge result its own text, its
interface (`face`) and the declarations whose interfaces it reads. go/types resolves the names, so no read is guessed.

The rule: what was checked of a declaration on a side holds in the merge if the declaration's text and every interface that it
reads are there exactly as on that side. `verdicts` decides it for each declaration; mergekernel/ is the same rule in Rattle, with
a proof, and decides instead when its program is given (RTCHECK_MERGE_KERNEL). A declaration that is as on neither side was seen
by nobody: it is checked again in the merge result.
"""
import os
import re
import shutil
import subprocess

from . import gobuild, info, native

KERNEL = info.ENV + "_MERGE_KERNEL"
GONE, AS_A, AS_B, NEITHER = 1, 2, 3, 0


def go(path):
    return path.endswith(".go") and not path.endswith("_test.go") or path.rsplit("/", 1)[-1] == "go.mod"


def write(folder, files):
    for path, data in files.items():
        p = os.path.join(folder, *path.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)


def tables(a, b, m):
    """The kernel's question: names, and the ten lists of numbers. Equal numbers mean equal texts."""
    names = sorted(set(m) | {r for s in (a, b) for x in s.values() for r in x["reads"]} | set(a) | set(b))
    place, seen = {n: i for i, n in enumerate(names)}, {None: 0}
    number = lambda x: seen.setdefault(x, len(seen))
    column = lambda side, what: [number(side[n][what] if n in side else None) for n in names]
    edges = lambda side: [(place[n], place[r]) for n in names if n in side for r in side[n]["reads"]]
    ea, eb = edges(a), edges(b)
    return names, dict(own_a=column(a, "own"), own_b=column(b, "own"), own_m=column(m, "own"),
                       face_a=column(a, "face"), face_b=column(b, "face"), face_m=column(m, "face"),
                       a_reader=[x for x, _ in ea], a_read=[y for _, y in ea], b_reader=[x for x, _ in eb], b_read=[y for _, y in eb])


def verdicts(t):
    """The rule in Python, in the words of mergekernel/crate/specs."""
    def moved(face, reader, read):
        return {r for r, i in zip(reader, read) if face[i] != t["face_m"][i]}
    bad_a, bad_b = moved(t["face_a"], t["a_reader"], t["a_read"]), moved(t["face_b"], t["b_reader"], t["b_read"])
    return [GONE if m == 0 else AS_A if m == t["own_a"][r] and r not in bad_a else AS_B if m == t["own_b"][r] and r not in bad_b else NEITHER
            for r, m in enumerate(t["own_m"])]


class KernelFailed(Exception):
    """A kernel was asked for and gave no answer that can be used. Never replaced by the Python form in silence."""


def decide(t):
    """(verdicts, who decided). With RTCHECK_MERGE_KERNEL set, the program built from mergekernel/ decides. What is proved of it does
    not cover how it reads and prints numbers, so its answer must also be the one of the Python form."""
    mine, program = verdicts(t), os.environ.get(KERNEL)
    if not program:
        return mine, "the Python form of the rule"
    order = ("own_a", "own_b", "own_m", "face_a", "face_b", "face_m", "a_reader", "a_read", "b_reader", "b_read")
    rows = [[len(t["own_m"]), len(t["a_read"]), len(t["b_read"])], *(t[k] for k in order)]
    try:
        p = subprocess.run([program], input="\n".join(" ".join(map(str, r)) for r in rows) + "\n", capture_output=True, text=True, timeout=300)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise KernelFailed(f"{KERNEL}: {e}") from None
    if p.returncode:
        raise KernelFailed(f"{KERNEL}: exit status {p.returncode}: {p.stderr.strip()[-300:]}")
    if p.stdout.split("\n") != ["".join(map(str, mine)), "not settled" if NEITHER in mine else "settled", ""]:
        raise KernelFailed(f"{KERNEL}: its answer is not that of the Python form of the rule, so one of them is wrong")
    return mine, "the Rattle kernel, and the Python form agrees"


def plain(error):
    """An error of the compiler without its place: lines move."""
    return re.sub(r"^([^:\s]+):\d+(:\d+)?", r"\1", error)


def check(repo, cache, base, a, b, antt=None):
    """The document for the Go part of a merge, or None if no Go file was changed."""
    trees = [repo.tree(x) for x in (base, a, b)]
    if not any(go(p) and trees[0].get(p) != t.get(p) for t in trees[1:] for p in set(t) | set(trees[0])):
        return None
    try:
        godump = native.go_tool()
    except native.ToolMissing as e:
        return {"state": "not checked", "why": str(e), "conflicts": 1}
    blobs, disk, clashes, _ = repo.merged_files(base, a, b, cache)
    stuck = [p for p in clashes if go(p)]
    trees = trees + ([] if stuck else [blobs])
    tmp = cache.temp()
    try:
        have = repo.blobs(s for t in trees for p, s in t.items() if go(p) and not (t is blobs and p in disk))
        roots = []
        for name, t in zip(("base", "a", "b", "merge"), trees):
            roots.append(os.path.join(tmp, name))
            os.makedirs(roots[-1])
            write(roots[-1], {p: disk[p] if t is blobs and p in disk else have[s] for p, s in t.items() if go(p)})
        try:
            got = godump.facts(roots)
        except (OSError, RuntimeError) as e:
            return {"state": "not checked", "why": f"the Go reader failed: {e}"[:600], "conflicts": 1}
        o, x, y = (g["items"] for g in got[:3])
        doc = {"state": "checked", "declarations": len(got[-1]["items"]), "write": both_wrote(o, x, y), "dependency": reads(o, x, y, "a", "b") + reads(o, y, x, "b", "a"),
               "side_errors": {n: g["errors"][:5] for n, g in zip("ab", got[1:3]) if g["errors"]}}
        if stuck:
            return {**doc, "state": "not checked", "why": f"git cannot merge {', '.join(stuck[:5])} as text, so there is no merge result to check",
                    "errors": [], "types": [], "conflicts": len(doc["write"]) + len(stuck)}
        merged = got[3]
        old = {plain(e) for g in got[1:3] for e in g["errors"]}
        doc["errors"] = [e for e in merged["errors"] if plain(e) not in old]
        names, t = tables(x, y, merged["items"])
        try:
            said, by = decide(t)
        except KernelFailed as e:
            return {**doc, "state": "not checked", "why": str(e), "types": [], "conflicts": len(doc["write"]) + len(doc["errors"]) + 1}
        open_ = [n for n, v in zip(names, said) if v == NEITHER]
        doc["decided_by"], doc["settled"] = by, {"as on a": said.count(AS_A), "as on b": said.count(AS_B)}
        doc["rechecked"] = open_
        doc["types"] = again(godump, roots[3], merged["items"], open_, antt)
        for root, side, name in ((roots[1], x, "a"), (roots[2], y, "b")):
            doc["types"] += worse(godump, roots[3], merged["items"], root, side, name, open_, antt)
        bad = {p["item"] for p in doc["types"]}
        broken = {e.split(":")[0] for e in doc["errors"]}
        for d in doc["dependency"]:
            r = merged["items"].get(d["reader"])
            d["result"] = "collides" if r is None or d["reader"] in bad or r["file"] in broken and not r.get("typed") else "holds" if r.get("typed") else "not covered by a type"
        doc["conflicts"] = len(doc["write"]) + len(doc["errors"]) + len(doc["types"])
        return doc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def changed(old, new, what):
    return {n for n in set(old) | set(new) if (old.get(n) or {}).get(what) != (new.get(n) or {}).get(what)}


def both_wrote(o, x, y):
    return [{"item": n, "file": (x.get(n) or y.get(n))["file"]} for n in sorted(changed(o, x, "text") & changed(o, y, "text"))
            if (x.get(n) or {}).get("text") != (y.get(n) or {}).get("text")]


def reads(o, x, y, xname, yname):
    """What x changed that others can see, and that a declaration which y wrote reads."""
    seen, mine = changed(o, x, "face") - changed(o, y, "face"), changed(o, y, "text")
    return [{"changed_by": xname, "item": i, "change": "added" if i not in o else "removed" if i not in x else "changed", "reader": n, "reader_side": yname}
            for n in sorted(mine & set(y)) for i in y[n]["reads"] if i in seen]


def again(godump, root, items, names, antt):
    """What the checker says in the merge result of the declarations that nobody has seen in it: values that are not
    shown to meet their types."""
    at = {(os.path.join(root, *items[n]["file"].split("/")), items[n]["line"]): n for n in names}
    packages = sorted({items[n]["package"] for n in names if items[n]["package"]})
    out = []
    for dump in godump.packs(root, packages) if packages else []:
        if not dump:
            continue
        spans = [(f["path"], f["line"], f["end"], at[f["path"], f["line"]]) for f in dump["funcs"] if (f["path"], f["line"]) in at]
        for file, line, col, what in gobuild.problems(dump, antt):
            n = next((n for f, first, last, n in spans if f == file and first <= line <= last), None) or at.get((file, line))
            if n is not None or not file:
                out.append({"item": n, "file": os.path.relpath(file, root).replace(os.sep, "/") if file else None, "line": line, "col": col, "what": what})
    return out


def worse(godump, root, items, side_root, side, name, names, antt):
    """What was shown on the side that a declaration's text comes from, and is not shown in the merge: a divisor whose
    type now allows 0, an index whose type has lost its bound."""
    names = [n for n in names if n in items and items[n].get("typed") and (side.get(n) or {}).get("text") == items[n]["text"]]
    found = []
    for r, facts in ((root, items), (side_root, side)):
        at = {(os.path.join(r, *facts[n]["file"].split("/")), facts[n]["line"]): n for n in names}
        got = {}
        for dump in godump.packs(r, sorted({facts[n]["package"] for n in names})) if names else []:
            got.update({at[k]: v for k, v in gobuild.shown_sites(dump, at, antt).items()})
        found.append(got)
    now, then = found
    word = {"division": "that the divisor is not 0", "index": "that the index is in range", "shift": "that the shift count is not negative", "nil": "that the pointer is not nil"}
    return [{"item": n, "file": items[n]["file"], "line": line, "col": 0, "what": f"{word.get(kind, 'the ' + kind)} was shown on {name}, and is not in the merge"}
            for n in names for (kind, line, ok), (_, _, was) in zip(now.get(n, ()), then.get(n, ())) if was and not ok and kind != "type"]


def human(g):
    out = [f"Go: {g['declarations']} declaration(s) in the merge" if g["state"] == "checked" else f"Go: NOT CHECKED: {g['why']}"]
    if "write" not in g:
        return out
    out += [f"  WRITE both changed {w['item']} ({w['file']})" for w in g["write"][:30]]
    out += [f"  BREAKS the build: {e}" for e in g["errors"][:20]]
    out += [f"  TYPE {t['file']}:{t['line']}: {t['item']}: {t['what']}" for t in g["types"][:30]]
    word = {"holds": "checked again in the merge: its types hold", "collides": "COLLIDES", "not covered by a type": "cannot tell: no type says what it needs"}
    out += [f"  {d['changed_by']} {d['change']} {d['item']}, which {d['reader']} of {d['reader_side']} reads: {word.get(d.get('result'), 'not checked')}" for d in g["dependency"][:30]]
    for side, errors in g["side_errors"].items():
        out.append(f"  {side} has errors of its own: {errors[0]}")
    if g["state"] == "checked":
        s, open_ = g["settled"], sum(1 for d in g["dependency"] if d["result"] == "not covered by a type")
        out.append(f"  as checked on a: {s['as on a']}, on b: {s['as on b']}; new to both and checked again: {len(g['rechecked'])}  (decided by {g['decided_by']})")
        out.append(f"  Go: {g['conflicts']} conflict(s)" if g["conflicts"] else "  Go: no conflict: every type condition that holds on a and on b holds in the merge"
                   + (f"; {open_} read(s) above have no type that says what they need" if open_ else ""))
    return out
