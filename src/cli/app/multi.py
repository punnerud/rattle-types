"""The commands for several agents on one code base: deps, impact, claim, release, claims, merge-check, guard, hook.

cli/README.md is the user's reference. The rule that every one of these commands keeps: an edge that the dependency
records cannot resolve is reported as `cannot tell`, never left out and never counted as "no conflict".
"""
import os
import sys

from . import collide, context, gitio, gobuild, gomerge, info, source
from .source import UsageError

SEES = (
    "each function's checking tree and code (so: which functions a change wrote, whatever the layout or their place in the file)",
    "interfaces: a def's parameters, defaults, decorators and declared types as written; the checked facts of its returns; "
    "a class's bases; a module-level value's binding; an import's target; a module's top-level code",
    "reads that the text settles: names bound at module level (imports followed through the project), attributes of modules and of "
    "classes named so, `self.x` found in the class or its bases, calls that the checker resolves, module constants",
    "obligations of the kinds the checker checks: item access `a[i]`, division, shift; and a condition that a function moved to its "
    "callers, at call sites whose arguments are constants",
)
NOT_SEEN = (
    "behaviour that changes inside an unchanged interface: a function that now returns other values of the same kind, raises "
    "something else, or does its work in another order",
    "calls through a receiver that is not resolved (`obj.method()` on an object of unknown class), getattr with a computed name, "
    "reflection, monkey-patching that the project does not show: where one of these may touch a change, the edge is `cannot tell`",
    "files that are not Python (configuration, templates, data, C extensions), and what tests expect",
    "a renamed or moved file or function: it is `removed` and `added`; folders without `__init__.py` (namespace packages) are not followed",
    "whether declared types are consistent: this is not a type checker. An annotation is a claim, compared as text",
)
MEANS = ("`no conflict found` means: no function written by both, no changed interface read through a resolved edge by code that the other side wrote, "
         "and no checked obligation worse in the merge result. It does not mean that the merged program does what both authors intended.")


def limits():
    return {"sees": list(SEES), "does_not_see": list(NOT_SEEN), "no_conflict_means": MEANS}


def epilog():
    return "\n".join(["What this command sees:"] + [f"  - {s}" for s in SEES] + ["What it does not see:"] + [f"  - {s}" for s in NOT_SEEN] + ["", MEANS])


def ref(state, fid):
    fr = state.functions[fid]
    return {"path": fr["path"], "name": fr["name"], "line": fr["line"]}


def open_repo(a, cwd=None):
    return gitio.Repo(cwd), context.Cache(on=not getattr(a, "no_cache", False))


def top_level(state, fids):
    return sorted(f for f in fids if not state.functions[f].get("nested"))


# ---------------------------------------------------------------- impact

def change_states(a, repo, cache):
    if bool(a.diff) + bool(a.staged) + bool(getattr(a, "worktree", False)) > 1:
        raise UsageError("--diff REV, --staged and --worktree are three different comparisons: give one")
    head = repo.head()
    if a.staged:
        return (repo.at(head, cache) if head else context.empty(cache)), repo.index(cache), {"mode": "staged", "base": head, "new": "the staged version"}
    if a.diff:
        return repo.at(a.diff, cache), repo.worktree(cache), {"mode": "diff", "base": repo.commit(a.diff), "new": "the working tree"}
    return (repo.at(head, cache) if head else context.empty(cache)), repo.worktree(cache), {"mode": "worktree", "base": head, "new": "the working tree"}


def because(old, new, fid):
    a, b = old.functions[fid], new.functions[fid]
    ca, cb = a.get("calls") or {}, b.get("calls") or {}
    out = [f"the checked interface of {c} changed" for c in sorted(cb) if c in ca and ca[c] != cb[c]]
    out += [f"its call of {c} is {'now' if c in cb else 'no longer'} resolved" for c in sorted(set(ca) ^ set(cb))]
    if a["hash"] != b["hash"]:
        out.append("a module constant that it names changed")
    return out or ["its project tree changed without its own text: the facts of its class's attributes, or a map that nothing changes"]


def site_rows(state, fid, rows):
    return [{**ref(state, fid), **r} for r in rows]


def impact(old, new):
    """What one change does: the body of `impact`, also used by `guard`."""
    fc, ic = collide.fn_changes(old, new), collide.item_changes(old, new)
    of, nf = old.functions, new.functions
    written = []
    for fid in sorted(fc):
        fr = (nf.get(fid) or of[fid])
        if fr.get("nested") and collide.outer(fid) in fc:
            continue
        c = fc[fid]
        row = {**ref(new if fid in nf else old, fid), "change": c["change"]}
        if c["change"] == "changed":
            row.update(tree_changed=c["tree_changed"], code_changed=c["code_changed"])
            if not c["tree_changed"]:
                row["note"] = "its checking tree is the same: the change lies in what the checker does not read"
        item = fr.get("item")
        row["interface"] = ic[item]["change"] if item in ic else "same" if c["change"] == "changed" else None
        written.append(row)
    interfaces = []
    for iid, ch in sorted(ic.items()):
        if ch["change"] == ["removed"]:
            res, cannot = collide.readers_of(old, iid)
            res = [(f, how) for f, how in res if f in nf and f not in fc]
            cannot = [(f, why) for f, why in cannot if f in nf]
        else:
            res, cannot = collide.readers_of(new, iid)
        interfaces.append({"interface": iid, **ch,
                           "readers": [{**ref(new, f), "how": how, "written_in_this_change": f in fc} for f, how in res],
                           "cannot_tell": [{**ref(new, f), "why": why} for f, why in cannot]})
    invalidated = top_level(new, (f for f, fr in nf.items() if fr.get("key") and f in of and of[f].get("key") != fr["key"] and f not in fc))
    changed = top_level(new, (f for f, c in fc.items() if c["change"] == "changed"))
    added = top_level(new, (f for f, c in fc.items() if c["change"] == "added"))
    worse, better, moved, fresh, same, pre_changed = [], [], [], [], 0, []
    for fid in changed + invalidated:
        ro, rn = old.result(fid), new.result(fid)
        cmp = collide.compare_sites(ro["sites"], rn["sites"])
        worse += site_rows(new, fid, cmp["worse"])
        better += site_rows(new, fid, cmp["better"])
        moved += site_rows(new, fid, cmp["moved"])
        fresh += site_rows(new, fid, [r for r in cmp["new"] if r["new"] in collide.BAD])
        same += cmp["same"]
        pre = lambda r: {p for s in r["sites"] for p in s.get("preconditions", ())}
        if pre(rn) - pre(ro):
            pre_changed.append(fid)
    for fid in added:
        fresh += site_rows(new, fid, [{"kind": s["kind"], "line": s["line"], "text": s["text"], "new": s["status"], **({"reason": s["reason"]} if s.get("reason") else {})}
                                      for s in new.result(fid)["sites"] if s["status"] in collide.BAD])
    cands = set(changed) | set(added)
    for fid in pre_changed:
        item = nf[fid].get("item")
        cands |= {f for f, _ in collide.readers_of(new, item)[0]} if item else set()
    calls = call_rows(new, old, cands)
    units = sum(1 for fr in nf.values() if fr.get("key"))
    return {"written": written, "interfaces": interfaces,
            "invalidated": [{**ref(new, f), "because": because(old, new, f)} for f in invalidated],
            "rechecked": {"functions": len(changed) + len(invalidated), "of": units, "written": len(changed), "invalidated": len(invalidated),
                          "sites_same": same, "worse": worse, "better": better, "moved_to_caller": moved, "new_unknown": fresh},
            "call_sites": calls,
            "summary": {"functions_written": len(written), "interfaces_changed": len(interfaces),
                        "readers_to_update": sum(1 for i in interfaces for r in i["readers"] if not r["written_in_this_change"]),
                        "cannot_tell": sum(len(i["cannot_tell"]) for i in interfaces), "invalidated": len(invalidated),
                        "rechecked": len(changed) + len(invalidated), "functions_checked_in_project": units,
                        "worse": len(worse), "better": len(better), "call_sites_not_met": len(calls)}}


def call_rows(new, old, fids, origin=None):
    """The call sites of some functions of `new` where a moved precondition is not shown to be met, and was met or
    was not there in `old` (origin: fid -> the state to compare with)."""
    rows = []
    for fid in sorted(fids):
        if fid not in new.functions:
            continue
        cs = context.call_sites(new, fid)
        if not cs:
            continue
        was_in = origin(fid) if origin else old
        before = {}
        if was_in is not None and fid in was_in.functions:
            before = {(c["callee"], c["precondition"], c["text"]): c["status"] for c in context.call_sites(was_in, fid)}
        for c in cs:
            was = before.get((c["callee"], c["precondition"], c["text"]))
            if c["status"] != "met" and was != c["status"]:
                rows.append({**ref(new, fid), **c, "line": c["line"], "was": was or "no such call, or no such precondition"})
    return rows


def cmd_impact(a):
    repo, cache = open_repo(a)
    old, new, head = change_states(a, repo, cache)
    doc = new_doc("impact")
    doc["change"] = head
    doc["project"] = {"root": repo.top.replace(os.sep, "/"), "base": old.counts(), "new": new.counts()}
    doc.update(impact(old, new))
    doc["limits"] = limits()
    doc["cache"] = cache.report()
    s, on = doc["summary"], a.fail_on or []
    reasons = {}
    if "worse" in on:
        reasons["obligations that got worse, or call sites where a moved precondition is no longer shown"] = s["worse"] + s["call_sites_not_met"]
    if "readers" in on:
        reasons["readers of a changed interface that this change did not write"] = s["readers_to_update"]
    if "cannot-tell" in on:
        reasons["edges that the records cannot resolve"] = s["cannot_tell"]
    doc["exit"] = {"code": info.EXIT_FAIL_ON if any(reasons.values()) else info.EXIT_OK, "fail_on": list(on), "reasons": reasons}
    return doc, doc["exit"]["code"]


# ---------------------------------------------------------------- merge-check

def origin_of(fid, fr, sides):
    """(state, its name) of the side whose text a function of the merge result is."""
    for s, name in sides:
        o = s.functions.get(fid)
        if o is not None and o["own"] == fr["own"] and o["code"] == fr["code"]:
            return s, name
    return None, None


def dependency(base, x, y, xname, yname, skip, textual):
    """(conflicts, cannot tell): interfaces that x changed and that functions which y wrote or added read."""
    ix, iy, cy = collide.item_changes(base, x), collide.item_changes(base, y), collide.fn_changes(base, y)
    conf, cannot = [], []
    for fid, c in sorted(cy.items()):
        if c["change"] not in ("changed", "added") or fid in skip or y.functions[fid].get("nested"):
            continue
        mod = collide.module_of(y, fid)
        for iid, ch in sorted(ix.items()):
            if iid in iy and iy[iid]["new"] == ch["new"]:
                continue                                      # both sides made the same change to it
            got = collide.edge(y, fid, iid, mod)
            if not got:
                continue
            files = {ch.get("path"), y.functions[fid]["path"]}
            row = {"interface": iid, "kind": ch["kind"], "change": ch["change"], **({"note": ch["note"]} if ch.get("note") else {}),
                   "changed_by": xname, "reader": ref(y, fid), "reader_side": yname, "reader_change": c["change"], "how": got[1],
                   "text_merge": "conflict in a file of this pair" if files & textual else "clean: git merges both files without complaint"}
            (conf if got[0] == "resolved" else cannot).append(row)
    return conf, cannot


def merge_check(repo, cache, base, a, b):
    sb, sa, sc = repo.at(base, cache), repo.at(a, cache), repo.at(b, cache)
    merged, textual, both = repo.merged(base, a, b, cache)
    textual_set = set(textual)
    ca, cb = collide.fn_changes(sb, sa), collide.fn_changes(sb, sc)
    writes, same_change = [], 0
    for fid in sorted(set(ca) & set(cb)):
        fa, fb = sa.functions.get(fid), sc.functions.get(fid)
        fr = fa or fb or sb.functions[fid]
        if fr.get("nested") and collide.outer(fid) in ca and collide.outer(fid) in cb:
            continue
        if (fa is None and fb is None) or (fa and fb and fa["own"] == fb["own"] and fa["code"] == fb["code"]):
            same_change += 1
            continue
        writes.append({"path": fr["path"], "name": fr["name"], "kind": "function", "a": ca[fid]["change"], "b": cb[fid]["change"],
                       "text_merge": "conflict" if fr["path"] in textual_set else "clean: git merges the file without complaint"})
    ia, ib = collide.item_changes(sb, sa), collide.item_changes(sb, sc)
    for iid in sorted(set(ia) & set(ib)):
        x, y = ia[iid], ib[iid]
        if x["new"] == y["new"] or x["kind"] in ("def", "method") and any(w["name"] == iid.partition(":")[2] and w["path"] == x.get("path") for w in writes):
            continue
        if x["kind"] in ("def", "method") and x["old"] == x["new"] and y["old"] == y["new"]:
            continue                                          # only the checked results differ: the semantic check's matter
        writes.append({"path": x.get("path"), "name": iid, "kind": x["kind"], "a": "; ".join(x["change"]), "b": "; ".join(y["change"]),
                       "text_merge": "conflict" if x.get("path") in textual_set else "clean: git merges the file without complaint"})
    skip = {f"{w['path']}::{w['name']}" for w in writes if w["kind"] == "function"}
    d1, t1 = dependency(sb, sa, sc, "a", "b", skip, textual_set)
    d2, t2 = dependency(sb, sc, sa, "b", "a", skip, textual_set)
    deps, cannot = d1 + d2, t1 + t2
    units = 0
    if merged is None:
        semantic = {"state": "not checked", "why": f"git cannot merge {sum(1 for p in textual if gitio.python(p))} Python file(s) as text, so there is no merge result to check",
                    "recheck": None, "worse": [], "call_sites": []}
    else:
        mf = merged.functions
        key = lambda s, fid: (s.functions.get(fid) or {}).get("key")
        sides = ((sa, "a"), (sc, "b"), (sb, "base"))
        units = sum(1 for fr in mf.values() if fr.get("key"))
        recheck = top_level(merged, (f for f, fr in mf.items() if fr.get("key") and fr["key"] not in (key(sa, f), key(sc, f), key(sb, f))))
        worse, better, notes = [], [], []
        for fid in recheck:
            o, name = origin_of(fid, mf[fid], sides)
            if o is None:
                o, name = (sb, "base") if fid in sb.functions else (None, None)
                notes.append({**ref(merged, fid), "note": "its text in the merge result is neither side's: both changed it and git merged the lines"
                              + ("; compared with the base" if o is not None else "; nothing to compare with")})
            if o is None:
                continue
            cmp = collide.compare_sites(o.result(fid)["sites"], merged.result(fid)["sites"])
            worse += [{**r, "compared_with": name} for r in site_rows(merged, fid, cmp["worse"] + cmp["moved"])]
            better += [{**r, "compared_with": name} for r in site_rows(merged, fid, cmp["better"])]
        cands = {f for f, c in list(ca.items()) + list(cb.items()) if c["change"] in ("changed", "added") and f in mf and not mf[f].get("nested")} | set(recheck)
        calls = call_rows(merged, None, cands, origin=lambda fid: origin_of(fid, mf[fid], sides)[0])
        semantic = {"state": "checked", "recheck": {"functions": len(recheck), "of": units, "names": [ref(merged, f) for f in recheck[:200]]},
                    "worse": worse, "better": better, "call_sites": calls, "notes": notes}
    clean_deps = sum(1 for d in deps if d["text_merge"].startswith("clean"))
    return {"text_merge": {"clean": not textual, "conflict_files": textual, "files_changed_by_both": len(both),
                           "note": "what `git merge-file` says of every file that both sides changed, whatever its language"},
            "write_conflicts": writes, "same_change_on_both_sides": same_change,
            "dependency_conflicts": deps, "cannot_tell": cannot, "semantic": semantic,
            "summary": {"write": len(writes), "write_git_clean": sum(1 for w in writes if w["text_merge"].startswith("clean")),
                        "dependency": len(deps), "dependency_git_clean": clean_deps,
                        "semantic": len(semantic["worse"]) + len(semantic["call_sites"]), "semantic_state": semantic["state"],
                        "cannot_tell": len(cannot), "recheck_set": semantic["recheck"]["functions"] if semantic["recheck"] else None,
                        "functions_checked_in_project": units or None, "functions_written": {"a": len(ca), "b": len(cb)}},
            "project": {"base": sb.counts(), "a": sa.counts(), "b": sc.counts(), **({"merge": merged.counts()} if merged is not None else {})}}


def cmd_merge_check(a):
    repo, cache = open_repo(a)
    if a.into:
        if len(a.revs) > 1:
            raise UsageError("with --into TARGET give at most one revision: the branch to merge (default HEAD)")
        target, mine = repo.commit(a.into), repo.commit(a.revs[0] if a.revs else "HEAD")
        base, x, y = repo.merge_base(target, mine), target, mine
        names = {"a": f"the target {a.into}", "b": f"the branch {a.revs[0] if a.revs else 'HEAD'}"}
    else:
        if len(a.revs) != 3:
            raise UsageError("merge-check needs BASE A B (three commits or branches), or --into TARGET [BRANCH]")
        base, x, y = (repo.commit(r) for r in a.revs)
        names = {"a": a.revs[1], "b": a.revs[2]}
    doc = new_doc("merge-check")
    doc["commits"] = {"base": base, "a": x, "b": y, "names": names}
    doc.update(merge_check(repo, cache, base, x, y))
    with gobuild.kernel(a) as antt:
        got = gomerge.check(repo, cache, base, x, y, antt)
    if got is not None:
        doc["go"] = got
    doc["limits"] = limits()
    doc["cache"] = cache.report()
    s, on = doc["summary"], a.fail_on or []
    reasons = {}
    if "conflict" in on:
        reasons.update({"write conflicts": s["write"], "dependency conflicts": s["dependency"], "semantic conflicts": s["semantic"],
                        "Python files that git cannot merge as text (no semantic check)": int(s["semantic_state"] != "checked"),
                        "Go": doc.get("go", {}).get("conflicts", 0)})
    if "cannot-tell" in on:
        reasons["edges that the records cannot resolve"] = s["cannot_tell"]
    doc["exit"] = {"code": info.EXIT_FAIL_ON if any(reasons.values()) else info.EXIT_OK, "fail_on": list(on), "reasons": reasons}
    return doc, doc["exit"]["code"]


# ---------------------------------------------------------------- deps

def folder_state(root, cache, declared=None):
    """A state of the Python files below a folder that is no git repository."""
    blobs, disk = {}, {}
    for f in source.walk(root, (".py", ".pyw")):
        rel = source.below(f, root) or os.path.relpath(f, root).replace(os.sep, "/")
        try:
            got = source.load(f)
        except OSError:
            continue
        blobs[rel], disk[rel] = got.blob, got.data
    return context.State(f"the files below {root.replace(os.sep, '/')}", blobs, lambda paths: {p: disk[p] for p in paths}, cache, declared)


def detect_root(start):
    """The folder of the project that a path belongs to: the nearest one above it with a pyproject.toml, setup.py or
    setup.cfg, else the top of its git repository, else its own folder. A repository inside another folder with such a file is a
    project of its own: the search never leaves it."""
    d = start = os.path.abspath(start if os.path.isdir(start) else os.path.dirname(os.path.abspath(start)))
    while True:
        if any(os.path.isfile(os.path.join(d, n)) for n in ("pyproject.toml", "setup.py", "setup.cfg")):
            return d, "the nearest folder with a pyproject.toml, setup.py or setup.cfg"
        up = os.path.dirname(d)
        if up == d or os.path.exists(os.path.join(d, ".git")):     # a folder, or a file in a worktree or submodule
            break
        d = up
    try:
        return gitio.Repo(start).top, "the top of the git repository"
    except UsageError:
        return start, "the folder of the path (no project file above it, no git repository)"


def state_around(path, a, cache):
    """(state, root) for a command about one path of the working tree: the repository's working tree, or with
    --project ROOT (or outside a repository) the files below the project's folder."""
    want = getattr(a, "project", None)
    start = os.path.dirname(os.path.abspath(path)) or "."
    if want in (None, "auto"):
        try:
            repo = gitio.Repo(start)
            return repo.worktree(cache), repo.top
        except UsageError:
            root, _ = detect_root(path)
            return folder_state(root, cache), root
    if not os.path.isdir(want):
        raise UsageError(f"--project {want}: no such folder")
    return folder_state(os.path.abspath(want), cache), os.path.abspath(want)


def find_function(state, root, spec):
    path, sep, name = spec.rpartition("::")
    if not sep or not path or not name:
        raise UsageError(f"{spec!r}: expected PATH::FUNCTION, such as pkg/mod.py::Class.method")
    rel = source.below(path, root)
    here = {fid: fr for fid, fr in state.functions.items() if fr["path"] == rel}
    if not here:
        status = (state.rec["files"].get(rel) or {}).get("status")
        raise UsageError(f"{path}: " + (f"{status}" if status and status != "ok" else f"no Python file of {state.label} at {rel} (untracked and ignored, or outside {root})"))
    hits = [fid for fid, fr in here.items() if fr["name"] == name] or [fid for fid, fr in here.items() if fr["name"].endswith("." + name)]
    if len(hits) != 1:
        raise UsageError(f"{path} has {'no' if not hits else len(hits)} function(s) named {name!r}; it has: {', '.join(fr['name'] for fr in here.values())[:400]}")
    return hits[0]


def cmd_deps(a):
    cache = context.Cache(on=not a.no_cache)
    path = a.target.rpartition("::")[0] or a.target
    state, root = state_around(path, a, cache)
    fid = find_function(state, root, a.target)
    fr = state.functions[fid]
    faces, items = state.rec["faces"], state.items
    item = fr.get("item")
    doc = new_doc("deps")
    doc["context"] = {"mode": "project", "root": root.replace(os.sep, "/"), "state": state.label, **state.counts()}
    doc["function"] = {**ref(state, fid), "end_line": fr["end_line"], "unit": fr.get("unit"),
                       "hashes": {"core_tree": fr["hash"], "own_tree": fr["own"], "code": fr["code"], "signature": (items.get(item) or {}).get("hash"),
                                  "checked_interface": (faces.get(item) or {}).get("digest"), "key": fr.get("key")},
                       "declared": ((items.get(item) or {}).get("sig") or {}).get("shown"),
                       **({"note": fr["note"]} if fr.get("note") else {})}
    reads = fr.get("reads")
    if reads is None:
        doc["reads"] = None
        doc["reads_note"] = ("a function inside another function: its reads are recorded for the outer function" if fr.get("nested")
                             else "no read record: the function is defined more than once in its module, or is not at the top of its module or class")
    else:
        mod = collide.module_of(state, fid)
        rows = [{"item": i, "kind": items[i]["kind"], "how": how, "hash": items[i]["hash"], "path": items[i]["path"], "line": items[i]["line"]} for i, how in reads.items()]
        doc["reads"] = {
            "calls": [{"unit": c, "checked_interface": d, "status": faces[c]["status"], "kind": faces[c]["kind"]} for c, d in (fr.get("calls") or {}).items()],
            "items": [r for r in rows if r["kind"] not in ("value", "class attribute", "import")],
            "constants": [r for r in rows if r["kind"] in ("value", "class attribute")],
            "imports": [r for r in rows if r["kind"] == "import"],
            "gateways": [{"module": m, "gateway": state.modules[m]["gateway"], "top_level_code": state.modules[m]["effects"], "path": state.modules[m]["path"]}
                         for m in sorted({mod, *fr.get("modules", ())}) if m in state.modules],
            "not_resolved": {"members": fr.get("members", []), "dynamic": fr.get("dynamic", [])}}
    if item:
        res, cannot = collide.readers_of(state, item)
        doc["read_by"] = {"resolved": [{**ref(state, f), "how": how} for f, how in res], "cannot_tell": [{**ref(state, f), "why": why} for f, why in cannot]}
    else:
        doc["read_by"] = None
    doc["limits"] = limits()
    doc["cache"] = cache.report()
    return doc, info.EXIT_OK


# ---------------------------------------------------------------- claims

def need_agent(a, repo):
    agent = collide.agent_label(a, repo)
    if not agent:
        raise UsageError(f"who is claiming? give --agent LABEL, set {info.ENV}_AGENT, or run `git config {info.NAME}.agent LABEL` in this working tree")
    return agent


def claim_row(c, mine=None):
    return {"id": c["id"], "agent": c["agent"], "created": c.get("created"), "base": c.get("base"), "intent": c.get("intent", ""),
            "interface": c.get("interface", "unspecified"), "given": c.get("given", []), "functions": len(c["targets"]), "files": c.get("files", []),
            "seen_in": c.get("seen_in", []), "released": c.get("released"), **({"mine": c["agent"] == mine} if mine else {})}


def cmd_claim(a):
    repo, cache = open_repo(a)
    agent = need_agent(a, repo)
    state = repo.worktree(cache)
    targets, files = collide.expand_targets(a.targets, state, repo, os.getcwd())
    base_commit = repo.commit(a.base) if a.base else repo.head()
    mine = collide.new_claim(agent, base_commit, targets, files, a.interface, a.intent, a.targets)
    claims, problems = collide.load_claims(repo, refs=not a.no_refs)
    others = [c for c in claims.values() if not c.get("released") and c["agent"] != agent]
    found = collide.collisions(mine, others, state)
    blocking = [c for c in found if c["kind"] in ("write", "dependency")]
    doc = new_doc("claim")
    written = not blocking or a.force
    if written:
        if blocking:
            mine["overrides"] = sorted({c["with"] for c in blocking})
        where = collide.write_claim(repo, mine)
        if a.stage:
            repo.ok("add", "--", where)
    doc["claim"] = {**claim_row(mine), "written": written, "file": where if written else None, "staged": bool(written and a.stage),
                    "forced": bool(blocking and a.force), "targets": targets[:200], "targets_in_all": len(targets)}
    doc["collisions"] = found
    doc["refused"] = bool(blocking and not a.force)
    doc["claims_read"] = {"active_of_others": len(others), "problems": problems, "refs": not a.no_refs}
    doc["next"] = ("not written: " + "; ".join(sorted({c["do"] for c in blocking}))) if doc["refused"] else \
        f"commit and push {where} so that other clones see the claim (the tool commits nothing)" + ("" if a.stage else f"; `git add {where}` first")
    doc["limits"] = limits()
    doc["exit"] = {"code": info.EXIT_FAIL_ON if doc["refused"] else info.EXIT_OK, "reasons": {"collisions that refuse the claim": len(blocking) if doc["refused"] else 0}}
    return doc, doc["exit"]["code"]


def cmd_release(a):
    repo, cache = open_repo(a)
    d = collide.claim_dir(repo)
    local, problems = collide.load_claims(repo, refs=False)
    if a.all:
        agent = need_agent(a, repo)
        ids = [i for i, c in local.items() if c["agent"] == agent and not c.get("released")]
    else:
        if not a.ids:
            raise UsageError("release needs the ID of a claim (a unique start of it is enough), or --all with --agent LABEL")
        ids = []
        for want in a.ids:
            hits = [i for i in local if i.startswith(want)]
            if len(hits) != 1:
                raise UsageError(f"{want}: {'no' if not hits else len(hits)} claim(s) of the working tree start so"
                                 + ("" if hits else " (a claim that is only on another branch is released there, or after that branch is merged here)"))
            ids.append(hits[0])
    done = []
    for i in ids:
        c, path = local[i], os.path.join(d, i + ".json")
        if a.delete:
            os.remove(path)
            done.append({"id": i, "agent": c["agent"], "how": "deleted", "file": f"{gitio.CLAIMS}/{i}.json"})
        else:
            c["released"] = collide.now()
            collide.write_claim(repo, c)
            done.append({"id": i, "agent": c["agent"], "how": "marked as released", "file": f"{gitio.CLAIMS}/{i}.json"})
    doc = new_doc("release")
    doc["released"] = done
    doc["problems"] = problems
    doc["next"] = ("commit the change of .rtcheck/claims so that other clones see the release. A claim that is marked as released stays as a file, so that a "
                   "branch that still holds the open copy is overruled when the two meet; --delete removes the file (do that once every branch has the release)")
    return doc, info.EXIT_OK


def cmd_claims(a):
    repo, cache = open_repo(a)
    mine = collide.agent_label(a, repo)
    claims, problems = collide.load_claims(repo, refs=not a.no_refs)
    head = repo.head()
    hs, ws = (repo.at(head, cache) if head else context.empty(cache)), repo.worktree(cache)
    rows = []
    for c in sorted(claims.values(), key=lambda c: (c.get("created") or "", c["id"])):
        if c.get("released") and not a.all:
            continue
        row = claim_row(c, mine)
        row["stale"] = [] if c.get("released") else collide.staleness(c, repo, hs, ws, head)
        rows.append(row)
    active = [c for c in claims.values() if not c.get("released")]
    pairs = []
    for i, c in enumerate(active):
        for col in collide.collisions(c, [o for o in active[i + 1:] if o["agent"] != c["agent"]], ws):
            pairs.append({"between": [c["id"], col["with"]], "agents": [c["agent"], col["agent"]], **{k: v for k, v in col.items() if k not in ("with", "agent")}})
    doc = new_doc("claims")
    doc["agent"] = mine
    doc["claims"] = rows
    doc["collisions"] = pairs
    doc["problems"] = problems
    doc["read_from"] = "the working tree" + ("" if a.no_refs else ", and every local and remote-tracking branch (as fetched: the tool fetches nothing)")
    doc["summary"] = {"active": len(active), "released": len(claims) - len(active), "stale": sum(bool(r["stale"]) for r in rows),
                      "collisions": sum(p["kind"] in ("write", "dependency") for p in pairs)}
    doc["exit"] = {"code": info.EXIT_OK}
    return doc, info.EXIT_OK


# ---------------------------------------------------------------- guard

def cmd_guard(a):
    repo, cache = open_repo(a)
    mine = collide.agent_label(a, repo)
    head = repo.head()
    old, new = (repo.at(head, cache) if head else context.empty(cache)), repo.index(cache)
    imp = impact(old, new)
    claims, problems = collide.load_claims(repo, refs=not a.no_refs)
    others = [c for c in claims.values() if not c.get("released") and (mine is None or c["agent"] != mine)]
    own = [c for c in claims.values() if not c.get("released") and mine is not None and c["agent"] == mine]
    reasons, warnings = [], []
    fc = collide.fn_changes(old, new)
    written = {f for f in fc if not (new.functions.get(f) or old.functions[f]).get("nested")}
    for c in others:
        fids, files = collide.claim_fids(c), set(c.get("files", ()))
        hit = sorted(f for f in written if f in fids or f.partition("::")[0] in files)
        if hit:
            reasons.append({"kind": "write: claimed by another agent", "claim": c["id"], "agent": c["agent"], "functions": hit[:50], "functions_in_all": len(hit),
                            "detail": f"{len(hit)} function(s) of this commit are claimed by {c['agent']} ({c.get('intent') or 'no intent given'})",
                            "do": f"take these functions out of the commit, or agree with {c['agent']} and let that claim be released first"})
    changed = {i["interface"]: i for i in imp["interfaces"]}
    for c in others:
        edges, cannot = [], []
        for fid in sorted(collide.claim_fids(c) - written):
            state = new if fid in new.functions else None
            if state is None:
                continue
            for iid in changed:
                got = collide.edge(state, fid, iid)
                if got:
                    (edges if got[0] == "resolved" else cannot).append({"function": fid, "reads": iid, "how": got[1], "change": changed[iid]["change"]})
        if edges:
            reasons.append({"kind": "dependency: an interface that a claimed function reads", "claim": c["id"], "agent": c["agent"], "edges": edges[:50], "edges_in_all": len(edges),
                            "detail": f"this commit changes {len({e['reads'] for e in edges})} interface(s) that functions claimed by {c['agent']} read",
                            "do": f"tell {c['agent']} the new interface before this lands (their work in progress reads the old one), or keep the old interface"})
        if cannot:
            warnings.append({"kind": "cannot tell", "claim": c["id"], "agent": c["agent"], "edges": cannot[:50], "edges_in_all": len(cannot),
                             "detail": f"{len(cannot)} read(s) by functions that {c['agent']} claims may touch an interface changed here; the records cannot resolve them"})
    r = imp["rechecked"]
    if r["worse"]:
        reasons.append({"kind": "semantic: an obligation that had a plan is now unknown", "sites": r["worse"][:50], "sites_in_all": len(r["worse"]),
                        "detail": f"{len(r['worse'])} site(s) were planned before this change and are unknown or not tried after it",
                        "do": "read each site: restore the guard or the bound that the plan rested on, or accept it knowingly with `git commit --no-verify`"})
    bad_calls = [c for c in imp["call_sites"] if c["status"] == "violated" or c["was"] == "met"]
    if bad_calls:
        reasons.append({"kind": "semantic: a moved precondition is not met at a call", "call_sites": bad_calls[:50], "call_sites_in_all": len(bad_calls),
                        "detail": f"{len(bad_calls)} call(s) pass constants that break a callee's precondition, or no longer show it met",
                        "do": "fix the argument, or check the condition before the call"})
    soft = [c for c in imp["call_sites"] if c not in bad_calls]
    if soft:
        warnings.append({"kind": "precondition not shown", "call_sites": soft[:50], "call_sites_in_all": len(soft),
                         "detail": f"{len(soft)} call(s) to a function whose result holds only under a condition on its arguments, with arguments that are not constants: nothing checks them"})
    mine_fids = set().union(*(collide.claim_fids(c) | {f for f in written if f.partition('::')[0] in c.get('files', ())} for c in own)) if own else set()
    unclaimed = sorted(written - mine_fids)
    if mine is None:
        warnings.append({"kind": "no agent label", "detail": f"no --agent, no {info.ENV}_AGENT and no `git config {info.NAME}.agent`: every open claim counts as another agent's"})
    elif unclaimed and (others or own):
        warnings.append({"kind": "written without a claim", "functions": unclaimed[:50], "functions_in_all": len(unclaimed),
                         "detail": f"{len(unclaimed)} function(s) of this commit are in no claim of {mine}: other agents could not see that they were being changed"})
    unparsed = new.counts()["files_not_parsed"]
    if unparsed:
        warnings.append({"kind": "cannot tell", "files": unparsed, "detail": f"{len(unparsed)} staged Python file(s) do not parse: nothing in them was compared"})
    doc = new_doc("guard")
    doc["agent"] = mine
    doc["change"] = {"mode": "staged", "base": head, "new": "the staged version"}
    doc["ok"] = not reasons
    doc["reasons"] = reasons
    doc["warnings"] = warnings
    doc["impact"] = imp
    doc["claims"] = {"active_of_others": len(others), "active_of_mine": len(own), "problems": problems, "refs": not a.no_refs}
    doc["limits"] = limits()
    doc["cache"] = cache.report()
    doc["exit"] = {"code": info.EXIT_FAIL_ON if reasons else info.EXIT_OK, "reasons": {r["kind"]: 1 for r in reasons}}
    return doc, doc["exit"]["code"]


# ---------------------------------------------------------------- the hook

MARK = "# rtcheck-hook 1"
HOOK = '''#!/usr/bin/env {python}
{mark}: written by `{name} hook install`. Remove with `{name} hook uninstall`, skip once with `git commit --no-verify`.
# Plain Python, no shell: git runs it through the line above on every platform (Git for Windows reads that line too).
import os
import subprocess
import sys

TOOL = {tool!r}
AGENT = {agent!r}
if not os.path.exists(TOOL):
    sys.stderr.write("{name} hook: the tool is not at " + TOOL + ": the commit was NOT checked. Install the hook again, or commit with --no-verify.\\n")
    sys.exit(1)
args = [sys.executable, "-I", TOOL, "guard"] + (["--agent", AGENT] if AGENT else [])
sys.exit(subprocess.call(args))
'''


def hook_path(repo):
    out = gitio.text(repo.ok("rev-parse", "--git-path", "hooks/pre-commit")).strip()
    return os.path.normpath(os.path.join(repo.top, out))


def hook_text(a):
    tool = os.path.abspath(a.tool or sys.argv[0])
    python = a.python or ("python" if sys.platform == "win32" else "python3")
    return HOOK.format(python=python, mark=MARK, name=info.NAME, tool=tool.replace(os.sep, "/"), agent=a.agent or None), tool


def cmd_hook(a):
    repo, _ = open_repo(a)
    path = hook_path(repo)
    text, tool = hook_text(a)
    doc = new_doc("hook")
    exists = os.path.exists(path)
    ours = False
    if exists:
        with open(path, "rb") as f:
            ours = MARK.encode() in f.read(400)
    doc["hook"] = {"action": a.action, "path": path.replace(os.sep, "/"), "existed": exists, "was_ours": ours, "tool": tool.replace(os.sep, "/"), "agent": a.agent or None}
    if a.action == "show":
        doc["hook"].update(written=False, text=text)
    elif a.action == "install":
        if not os.path.isfile(tool):
            raise UsageError(f"{tool}: the hook would call this file and it is not there; give --tool PATH (the zipapp)")
        if exists and not ours and not a.force:
            raise UsageError(f"{path} is a hook that this tool did not write: it is left alone. Call `{info.NAME} guard` from it yourself, or give --force to replace it")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:        # LF also on Windows: the first line is read by git's sh
            f.write(text)
        try:
            os.chmod(path, 0o755)                                        # needed where files have modes; nothing to do on Windows
        except OSError:
            pass
        doc["hook"].update(written=True, replaced_another=bool(exists and not ours))
    else:
        if exists and not ours:
            raise UsageError(f"{path} is a hook that this tool did not write: it is left alone")
        if exists:
            os.remove(path)
        doc["hook"].update(written=False, removed=exists)
    return doc, info.EXIT_OK


def new_doc(command):
    from . import main
    return main.base_doc(command)


# ---------------------------------------------------------------- the short text

def _fn(r):
    return f"{r['path']}::{r['name']}"


def _more(rows, n=12):
    return [f"    ... and {len(rows) - n} more (--json has all)"] if len(rows) > n else []


def _limits_line():
    return ["limits: behaviour inside an unchanged interface, calls through objects of unknown class, reflection, non-Python files and tests' "
            "expectations are not seen (--help has the list). `cannot tell` is not `no conflict`."]


def _cache_line(doc):
    c = doc.get("cache") or {}
    return [f"cache: {c['files']} file(s), {c['bytes']} bytes at {c['where']}"] if c.get("where") else []


def human_impact(doc, head=True):
    s, out = doc["summary"], []
    if head:
        ch = doc["change"]
        out.append(f"impact of {ch['new']} against {(ch['base'] or 'nothing')[:12]}: {s['functions_written']} function(s) written, {s['interfaces_changed']} interface(s) changed, "
                   f"{s['invalidated']} other function(s) invalidated; rechecked {s['rechecked']} of {s['functions_checked_in_project']}")
    for w in doc["written"][:40]:
        face = w.get("interface")
        out.append(f"  written  {_fn(w)}  [{w['change']}]" + (f"  interface: {'; '.join(face) if isinstance(face, list) else face}" if face else "")
                   + (f"  ({w['note']})" if w.get("note") else ""))
    out += _more(doc["written"], 40)
    for i in doc["interfaces"]:
        out.append(f"  interface {i['interface'] if not i['interface'].endswith(':') else 'module ' + i['interface'][:-1]} ({i['kind']}): {'; '.join(i['change'])}"
                   + (f"  [{i['note']}]" if i.get("note") else ""))
        todo = [r for r in i["readers"] if not r["written_in_this_change"]]
        for r in todo[:12]:
            out.append(f"    read by {_fn(r)} L{r['line']} ({r['how']}): NOT written in this change")
        out += _more(todo)
        done = len(i["readers"]) - len(todo)
        if done:
            out.append(f"    {done} reader(s) were written in this change")
        for r in i["cannot_tell"][:6]:
            out.append(f"    cannot tell: {_fn(r)}: {r['why']}")
        out += _more(i["cannot_tell"], 6)
    for v in doc["invalidated"][:20]:
        out.append(f"  invalidated {_fn(v)}: {'; '.join(v['because'])}")
    out += _more(doc["invalidated"], 20)
    r = doc["rechecked"]
    for word, rows in (("WORSE", r["worse"]), ("better", r["better"]), ("now moved to the caller", r["moved_to_caller"]), ("new and unknown", r["new_unknown"])):
        for x in rows[:20]:
            out.append(f"  {word}: {_fn(x)} L{x['line']} {x['kind']} `{x['text']}`: " + (f"{x['old']} -> " if x.get("old") else "") + x["new"] + (f" ({x['reason']})" if x.get("reason") else ""))
        out += _more(rows, 20)
    for c in doc["call_sites"][:20]:
        out.append(f"  call site {_fn(c)} L{c['line']} `{c['text']}`: precondition `{c['precondition']}` of {c['callee']} is {c['status'].upper()} (was: {c['was']})")
    out += _more(doc["call_sites"], 20)
    out.append(f"  recheck: {r['functions']} of {r['of']} function(s) ({r['written']} written, {r['invalidated']} invalidated); {len(r['worse'])} worse, {len(r['better'])} better, {r['sites_same']} site(s) as before")
    return out


def human(doc):
    cmd, out = doc["command"], []
    if cmd == "impact":
        out = human_impact(doc) + _cache_line(doc) + _limits_line()
    elif cmd == "merge-check":
        s, c = doc["summary"], doc["commits"]
        out.append(f"merge-check base {c['base'][:12]}  a {c['a'][:12]} ({c['names']['a']})  b {c['b'][:12]} ({c['names']['b']})")
        t = doc["text_merge"]
        out.append("git's text merge: " + ("clean" if t["clean"] else f"CONFLICT in {', '.join(t['conflict_files'][:8])}") + f" ({t['files_changed_by_both']} file(s) changed by both)")
        out.append(f"write conflicts: {s['write']}" + (f" ({s['write_git_clean']} in files that git merges without complaint)" if s["write"] else ""))
        for w in doc["write_conflicts"][:30]:
            out.append(f"  WRITE {w['path']}::{w['name']} ({w['kind']}): a {w['a']}, b {w['b']}; text merge: {w['text_merge']}")
        out += _more(doc["write_conflicts"], 30)
        out.append(f"dependency conflicts: {s['dependency']}" + (f" ({s['dependency_git_clean']} that git's text merge does not show)" if s["dependency"] else ""))
        for d in doc["dependency_conflicts"][:30]:
            out.append(f"  DEPENDENCY {d['changed_by']} changed {d['interface']} ({'; '.join(d['change'])}); {d['reader_side']} {d['reader_change']} {_fn(d['reader'])}, which reads it ({d['how']}); text merge: {d['text_merge']}"
                       + (f"  [{d['note']}]" if d.get("note") else ""))
        out += _more(doc["dependency_conflicts"], 30)
        sem = doc["semantic"]
        if sem["state"] != "checked":
            out.append(f"semantic: NOT CHECKED: {sem['why']}")
        else:
            out.append(f"semantic conflicts: {s['semantic']}; rechecked {sem['recheck']['functions']} of {sem['recheck']['of']} function(s) (those whose key is new in the merge result)")
            for x in sem["worse"][:20]:
                out.append(f"  SEMANTIC {_fn(x)} L{x['line']} {x['kind']} `{x['text']}`: {x['old']} in {x['compared_with']} -> {x['new']} in the merge result")
            for x in sem["call_sites"][:20]:
                out.append(f"  SEMANTIC call {_fn(x)} L{x['line']} `{x['text']}`: precondition `{x['precondition']}` of {x['callee']} is {x['status'].upper()} in the merge result (was: {x['was']})")
            for x in sem.get("notes", [])[:6]:
                out.append(f"  note {_fn(x)}: {x['note']}")
        out.append(f"cannot tell: {s['cannot_tell']}")
        for d in doc["cannot_tell"][:12]:
            out.append(f"  CANNOT TELL {d['changed_by']} changed {d['interface']} ({'; '.join(d['change'])}); {_fn(d['reader'])} of {d['reader_side']}: {d['how']}")
        out += _more(doc["cannot_tell"], 12)
        if doc.get("go"):
            out += gomerge.human(doc["go"])
        out += _cache_line(doc) + _limits_line()
    elif cmd == "deps":
        f, h = doc["function"], doc["function"]["hashes"]
        out.append(f"{_fn(f)}  L{f['line']}-{f['end_line']}  ({doc['context']['state']}: {doc['context']['functions']} functions in {doc['context']['modules']} modules)")
        out.append("  hashes: " + "  ".join(f"{k} {(v or 'none')[:12]}" for k, v in h.items()))
        if f.get("declared") is not None:
            out.append(f"  declared: ({f['declared']})")
        if f.get("note"):
            out.append(f"  note: {f['note']}")
        r = doc["reads"]
        if r is None:
            out.append(f"  reads: {doc['reads_note']}")
        else:
            out.append("  reads:")
            for c in r["calls"]:
                out.append(f"    call      {c['unit']}  checked interface {c['checked_interface'][:12]} ({c['status']} {c['kind']})")
            for kind in ("items", "constants", "imports"):
                for x in r[kind]:
                    out.append(f"    {kind[:-1]:9} {x['item']}  {x['kind']}, {x['how']}  hash {x['hash'][:12]}")
            for g in r["gateways"]:
                out.append(f"    gateway   {g['module']}  {g['gateway'][:12]}  top-level code {g['top_level_code'][:12]}")
            nr = r["not_resolved"]
            if nr["members"]:
                out.append(f"    not resolved (cannot tell): .{', .'.join(nr['members'][:30])}" + (" ..." if len(nr["members"]) > 30 else ""))
            if nr["dynamic"]:
                out.append(f"    dynamic (cannot tell): {', '.join(nr['dynamic'])}")
        rb = doc["read_by"]
        if rb is None:
            out.append("  read by: not an item that a name can read (nested, or defined more than once)")
        else:
            out.append(f"  read by: {len(rb['resolved'])} resolved, {len(rb['cannot_tell'])} cannot tell")
            for x in rb["resolved"][:30]:
                out.append(f"    {_fn(x)} L{x['line']} ({x['how']})")
            out += _more(rb["resolved"], 30)
            for x in rb["cannot_tell"][:10]:
                out.append(f"    cannot tell: {_fn(x)}: {x['why']}")
            out += _more(rb["cannot_tell"], 10)
        out += _limits_line()
    elif cmd == "claim":
        c = doc["claim"]
        out.append((f"claim {c['id']} of {c['agent']}: {c['functions']} function(s), interface {c['interface']}" + (f", {len(c['files'])} whole file(s)" if c["files"] else "")
                    + (f"  -> {c['file']}" + (" (FORCED over collisions)" if c["forced"] else "") if c["written"] else "  REFUSED, nothing written")))
        for col in doc["collisions"]:
            n = col.get("functions_in_all") or col.get("edges_in_all") or 0
            first = (col.get("functions") or [f"{e['function']} reads {e['reads']} ({e['how']})" for e in col.get("edges", [])])[:4]
            out.append(f"  {col['kind'].upper()} with claim {col['with']} of {col['agent']}: {n}: {'; '.join(first)}" + (" ..." if n > 4 else ""))
            out.append(f"    do: {col['do']}")
        out.append(doc["next"])
    elif cmd == "release":
        out = [f"{r['how']}: claim {r['id']} of {r['agent']} ({r['file']})" for r in doc["released"]] or ["nothing to release"]
        out.append(doc["next"])
    elif cmd == "claims":
        s = doc["summary"]
        out.append(f"claims: {s['active']} active, {s['released']} released, {s['stale']} stale, {s['collisions']} collision(s); read from {doc['read_from']}")
        for c in doc["claims"]:
            out.append(f"  {c['id']}  {c['agent']}{' (mine)' if c.get('mine') else ''}  {c['created']}  {c['functions']} function(s), interface {c['interface']}"
                       + (f"  RELEASED {c['released']}" if c.get("released") else "") + (f"  `{c['intent']}`" if c.get("intent") else "") + f"  [{', '.join(c['seen_in'])}]")
            for w in c["stale"]:
                out.append(f"    STALE: {w}")
        for p in doc["collisions"]:
            out.append(f"  {p['kind'].upper()} between {p['between'][0]} ({p['agents'][0]}) and {p['between'][1]} ({p['agents'][1]}): {p.get('functions_in_all') or p.get('edges_in_all')}")
        out += [f"  problem: {p}" for p in doc["problems"]]
    elif cmd == "guard":
        out.append(f"guard ({'agent ' + doc['agent'] if doc['agent'] else 'no agent label'}): " + ("ok" if doc["ok"] else f"BLOCKED, {len(doc['reasons'])} reason(s)"))
        for r in doc["reasons"]:
            out.append(f"  BLOCKED {r['kind']}: {r['detail']}")
            for x in (r.get("functions") or [])[:8]:
                out.append(f"    {x}")
            for e in (r.get("edges") or [])[:8]:
                out.append(f"    {e['function']} reads {e['reads']} ({'; '.join(e['change'])})")
            for x in (r.get("sites") or [])[:8]:
                out.append(f"    {_fn(x)} L{x['line']} {x['kind']} `{x['text']}`: {x['old']} -> {x['new']}")
            for x in (r.get("call_sites") or [])[:8]:
                out.append(f"    {_fn(x)} L{x['line']} `{x['text']}`: `{x['precondition']}` of {x['callee']} is {x['status']}")
            out.append(f"    do: {r['do']}")
        for w in doc["warnings"]:
            out.append(f"  warning ({w['kind']}): {w['detail']}")
        out += human_impact(doc["impact"], head=False) + _limits_line()
    elif cmd == "hook":
        h = doc["hook"]
        if h["action"] == "show":
            out = [f"would write {h['path']}:", h["text"].rstrip("\n")]
        elif h["action"] == "install":
            out = [f"wrote {h['path']}: it runs `{info.NAME} guard` before every commit" + (" (replaced another hook)" if h.get("replaced_another") else ""),
                   f"tool: {h['tool']}" + (f"; agent: {h['agent']}" if h["agent"] else "; no agent label baked in")]
        else:
            out = [f"removed {h['path']}" if h.get("removed") else f"no hook at {h['path']}"]
    return out
