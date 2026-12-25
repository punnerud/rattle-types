"""The commands. cli/README.md is the reference for a user; this file's own rule is short:

    exit status 0   the tool ran, whatever it found
                1   only with --fail-on, when its condition holds
                2   the request could not be met as given (usage); with --json a JSON error object is printed too
                3   the tool itself failed (or its self-test did); a JSON error object says how
"""
import argparse
import os
import sys
import time
import traceback

from . import gobuild, typed, info, languages, report, source
from .source import UsageError

FAIL_ON = ("unknown", "unvalidated", "guessed")
SCOPE = ("each function is read alone in its module, as the index hashes it: no project around it, no stubs, "
         "no interfaces of the functions it calls")
SCOPE_PROJECT = ("functions that are units of the project are checked with the project around them: the checked interfaces of the "
                 "functions they call, the facts of their class's attributes, and conditions that callees moved to their callers "
                 "at call sites with constant arguments. Each function says which context its result came from. The index is still "
                 "looked up by the hash of the function alone in its module: a row of the index says nothing about this project")


# ---------------------------------------------------------------- one file

def analyse(item, antt=None, detail=False, only=None, keep=False, project=None):
    """One file's record. item: {"path": as printed, "data": bytes in blob form, "eol", "note", "old": the old
    version's bytes or None, "diff": is this a comparison}. only: qualified names to keep. keep: also return the
    parsed module (for the similarity search). project: (context.State, the file's path in it) or None: every
    function alone in its module. Returns (record, module or None)."""
    path, data = item["path"], item["data"]
    a = languages.adapter_for(path)
    rec = {"path": path, "language": a.LANGUAGE, "status": "ok", "blob": source.blob_hash(data), "eol": item.get("eol", "lf"),
           "bom": data.startswith(b"\xef\xbb\xbf")}
    if item.get("note"):
        rec["note"] = item["note"]
    try:
        m = languages.module(a, data, path)
    except a.SourceError as e:
        rec.update(status=getattr(e, "status", "syntax error"), detail=str(e), functions=[])
        return rec, None
    rec["encoding"] = m.text()[0]
    picked = m.functions
    old = None
    if item.get("diff"):
        old = old_side(a, item.get("old"), path)
        picked = [d for d in m.functions if changed(d, old)]
        now = {d["hash"] for d in m.functions}
        names = {d["qualname"] for d in m.functions}
        rec["diff"] = {"old": old["state"], "functions": len(m.functions), "reported": len(picked),
                       "unchanged": len(m.functions) - len(picked),
                       "removed": sorted(q for q, h in old["names"].items() if q not in names and h not in now)}
    if only is not None:
        picked = [d for d in picked if d["qualname"] in only]
    rec["functions"] = []
    if m.failed:
        rec["not_lowered"] = list(m.failed)
    if getattr(m, "refused", None):
        rec["refused"] = dict(m.refused)
    if getattr(m, "notes", None):
        rec["notes"] = list(m.notes)
    for d in picked:
        f = {**a.identity(d), "index": None}
        if old is not None:
            f["diff"] = {"change": "changed" if d["qualname"] in old["names"] else "added",
                         "text_changed": d["anchor"] not in old["anchors"]}
        try:
            got, f["context"] = in_context(a, m, d, antt, detail, project, rec["blob"])
        except RecursionError:
            f["context"] = {"mode": "module"}
            got = {"sites": [], "too_large": False}
            f["note"] = "nested too deeply for the checker on this platform: its sites were not tried"
        if got is None:
            f["sites"] = []
            f["note"] = f"nested in {d['qualname'].split('.<locals>.')[0]}: not a unit of the checker; its sites are among that function's"
        else:
            f["sites"] = got["sites"]
            if got["too_large"]:
                f["note"] = "over the checker's budget: its sites are `not tried`"
        rec["functions"].append(f)
    return rec, (m if keep else None)


def in_context(a, m, d, antt, detail, project, blob):
    """(the findings of one function, the context they were made in). With a project, a function that is a unit of
    it is checked with the project around it; every other one alone in its module, with the reason."""
    if project is None:
        return a.findings(m, d, antt, detail), {"mode": "module"}
    state, rel = project
    fid = f"{rel}::{d['qualname']}"
    why = None
    if a is not languages.pyadapter:
        why = "a project around a function is read for Python only"
    elif rel is None or rel not in state.blobs:
        why = "the file is not below the project's folder"
    elif state.blobs[rel] != blob:
        why = "these bytes are not the working tree's (a staged or an old version): the project is read from the working tree"
    elif fid not in state.functions or not state.functions[fid].get("unit"):
        why = (state.functions.get(fid) or {}).get("note") or "not a unit of the project (inside another function, or its file did not parse there)"
    if why:
        return a.findings(m, d, antt, detail), {"mode": "module", "why": why}
    from . import context
    got = state.check(fid, detail, antt)
    faces = state.rec["faces"]
    ctx = {"mode": "project", "unit": state.functions[fid]["unit"],
           "interfaces_used": [{"unit": c, "hash": h, "status": (faces.get(c) or {}).get("status"), "kind": (faces.get(c) or {}).get("kind")} for c, h in got["used"].items()],
           "call_sites": context.call_sites(state, fid)}
    return got, ctx


def changed(d, old):
    """Only a hash says "unchanged": a function is reported unless its core-tree hash is one of the old version's.
    (Its text may be untouched while a module constant that it names changed; its text may have moved or lost a
    comment while its tree did not.)"""
    return d["hash"] not in old["hashes"]


def old_side(a, data, path):
    """What the old version of a file says: the hashes, names and anchors of its functions. Every function of both
    versions is hashed; the text diff decided only which files were opened."""
    out = {"hashes": set(), "names": {}, "anchors": set(), "state": "none: the file is new"}
    if data is None:
        return out
    try:
        m = languages.module(a, data, path)
    except a.SourceError:
        out["state"] = "not parsed: every function of the new version is reported"
        return out
    out["state"] = "parsed"
    for d in m.functions:
        out["hashes"].add(d["hash"])
        out["anchors"].add(d["anchor"])
        out["names"][d["qualname"]] = d["hash"]
    return out


def _work(item):
    """One file in a worker process (`--jobs`). Started with `spawn` on every platform, so it must be importable."""
    info.seed_rules()
    return analyse(item)[0]


# ---------------------------------------------------------------- which files, and their bytes

def plain_items(paths, git):
    """(items, records of files that are not read) for PATH arguments without a diff."""
    items, others, seen = [], [], set()
    for p in paths:
        if not os.path.exists(source.longpath(p)):
            raise UsageError(f"{p}: no such file or folder")
        explicit = not os.path.isdir(source.longpath(p))
        for f in ([p] if explicit else source.walk(p, languages.all_extensions())):
            key = source.same_file_key(f)
            if key in seen:
                continue
            seen.add(key)
            shown = source.shown(f)
            if languages.adapter_for(f) is None:
                others.append(unsupported(shown))
                continue
            try:
                got = source.load(f, git)
            except OSError as e:
                others.append({"path": shown, "language": languages.adapter_for(f).LANGUAGE, "status": "unreadable", "detail": e.strerror or str(e), "functions": []})
                continue
            items.append({"path": shown, "data": got.data, "eol": got.eol, "note": got.note})
    return items, others


def unsupported(shown):
    return {"path": shown, "language": languages.other_language(shown), "status": languages.UNSUPPORTED, "functions": []}


def diff_items(paths, rev, staged, git):
    """(items, other records, header) for --diff REV (the working tree against REV, untracked files included) or
    --staged (the staged version against HEAD). git's list of changed files is the hint for which files to open;
    which functions changed is decided by hashing both versions."""
    top = git.top()
    base = rev if not staged else (rev or "HEAD")
    args = ["diff", "--name-status", "-z", "-M"] + (["--cached"] if staged else []) + [base, "--", *(paths or ["."])]
    code, out, err = git.run(*args)
    if code != 0:
        raise UsageError(f"git diff failed: {err}")
    parts = out.decode("utf-8", "surrogateescape").split("\0")
    entries, i = [], 0
    while i < len(parts) and parts[i]:
        st = parts[i][0]
        if st in "RC":
            entries.append((st, parts[i + 1], parts[i + 2]))
            i += 3
        else:
            entries.append((st, parts[i + 1], parts[i + 1]))
            i += 2
    if not staged:
        code, out, _ = git.run("ls-files", "--others", "--exclude-standard", "-z", "--full-name", "--", *(paths or ["."]))
        entries += [("A", p, p) for p in out.decode("utf-8", "surrogateescape").split("\0") if p] if code == 0 else []
    items, others = [], []
    for st, old_path, new_path in sorted(entries, key=lambda e: e[2]):
        full = os.path.join(top, *new_path.split("/"))
        shown = source.shown(full)
        a = languages.adapter_for(new_path)
        if a is None:
            if languages.other_language(new_path):
                others.append(unsupported(shown))
            continue
        old = git.blob(f"{base}:{old_path}") if st not in "A" else None
        if st == "D":
            m = old_side(a, old, shown)
            others.append({"path": shown, "language": a.LANGUAGE, "status": "deleted", "functions": [],
                           "diff": {"old": m["state"], "functions": 0, "reported": 0, "unchanged": 0, "removed": sorted(m["names"])}})
            continue
        if staged:
            data = git.blob(f":{new_path}")
            if data is None:
                continue
            item = {"path": shown, "data": data, "eol": "lf" if b"\r\n" not in data else "crlf-kept",
                    "note": "the staged version, as git stores it"}
        else:
            try:
                got = source.load(full, git)
            except OSError as e:
                others.append({"path": shown, "language": a.LANGUAGE, "status": "unreadable", "detail": e.strerror or str(e), "functions": []})
                continue
            item = {"path": shown, "data": got.data, "eol": got.eol, "note": got.note}
        if st in "RC":
            item["note"] = (item.get("note") + "; " if item.get("note") else "") + f"compared with {old_path} (git calls it {'renamed' if st == 'R' else 'copied'})"
        items.append({**item, "old": old, "diff": True})
    head = {"mode": "staged" if staged else "diff", "rev": base, "files_git_lists": len(entries),
            "rule": "a function is reported if its core-tree hash is not among the hashes of the old version of its file; git's diff only chose the files"}
    return items, others, head


# ---------------------------------------------------------------- the index pass

def open_index(a):
    where = a.index or os.environ.get(info.ENV_INDEX)
    if not where:
        return None
    from . import indexio
    return indexio.Index(where, cache=not a.no_cache, timeout=a.timeout)


def index_header(ix):
    if ix is None:
        return {"configured": False, "where": None, "state": "no index configured", "detail": f"give --index DIR_OR_URL or set {info.ENV_INDEX}"}
    return ix.header()


def index_block(ix, f, lookup=None):
    """The block `index` of a function, and its sites' words from the index where a row matches them."""
    if ix is None:
        return {"status": "no index configured"}
    from . import indexio
    blk = ix.lookup(bytes.fromhex(f["hash"]), language=f.get("language", "python"), **({"find": lookup} if lookup else {}))
    if blk.get("validations") and f.get("sites"):
        indexio.merge(f["sites"], f["line"], blk)
    return blk


def add_similar(ix, blk, adapter, module, name, top):
    if ix is None or top <= 0 or blk.get("status") != "not found" or module is None:
        return
    d = next(d for d in module.functions if d["qualname"] == name)
    got, bad = ix.similar({"hash": d["hash"], "shape": d["shape"], "feats": adapter.features(d), "nodes": d["nodes"], "language": adapter.LANGUAGE}, top)
    blk["similar"] = got
    if bad:
        blk["similar_failed"] = bad


# ---------------------------------------------------------------- commands

def tool():
    b = info.build_info()
    return {k: b.get(k) for k in ("name", "version", "tool_hash", "rules_hash", "commit", "dirty", "dirty_files", "source", "built", "pinned", "python", "platform")}


def base_doc(command):
    return {"schema": info.SCHEMA, "tool": tool(), "command": command}


def make_antt(a):
    if not getattr(a, "antt", None):
        return None
    import tempfile
    from . import anttrun
    rattle = anttrun.find_rattle(a.antt, a.rattle)
    k = anttrun.Local(a.antt, rattle, tempfile.mkdtemp(prefix=info.NAME + "-antt-"))
    try:
        k.warm()
    except BaseException:
        k.close()
        raise
    return k


def judgement(antt):
    if antt is None:
        return {"judged_locally": False, "judgement": report.NOT_JUDGED, "antt": None}
    return {"judged_locally": True, "antt": antt.header(),
            "judgement": "every proof plan was sent to AnTT, and `proved (local)` is its yes on this machine, for this function alone in its module"}


def open_project(a, paths):
    """(state, root, the header's block) for --project, or (None, None, {"mode": "module"})."""
    if not a.project:
        if a.typeshed:
            raise UsageError("--typeshed is used with --project: a function alone in its module reads no stubs")
        return None, None, {"mode": "module"}
    from . import context, multi
    if a.project == "auto":
        root, how = multi.detect_root(paths[0] if paths else os.getcwd())
    else:
        root, how = os.path.abspath(a.project), "given with --project"
        if not os.path.isdir(source.longpath(root)):
            raise UsageError(f"--project {a.project}: no such folder")
    typeshed = a.typeshed or os.environ.get(info.ENV_TYPESHED)
    declared = None
    if typeshed:
        if not os.path.isdir(os.path.join(typeshed, "stdlib")):
            raise UsageError(f"{typeshed}: not a checkout of typeshed (it has no stdlib/ folder)")
        from pyport import declared as D
        declared = lambda mods: D.Declared(mods, root=typeshed)
    state = multi.folder_state(root, context.Cache(on=False), declared)
    state.load()
    head = {"mode": "project", "root": root.replace(os.sep, "/"), "root_from": how, **{k: v for k, v in state.counts().items() if k != "from_cache"},
            "typeshed": typeshed.replace(os.sep, "/") if typeshed else None,
            "declared": ("annotations of the project and the stubs of typeshed, both as claims: a result that rests on one lists it"
                         if typeshed else "the kinds that parameter annotations name, as claims; no stubs (give --typeshed DIR)")}
    return state, root, head


def cmd_check(a):
    t0 = time.perf_counter()
    if a.diff and a.staged:
        raise UsageError("--diff REV and --staged are two different comparisons: give one")
    git = source.Git()
    diff_head = None
    if a.diff or a.staged:
        items, others, diff_head = diff_items(a.paths, a.diff, a.staged, git)
    else:
        if not a.paths:
            raise UsageError("check needs a PATH (a file or a folder), or --diff REV, or --staged")
        items, others = plain_items(a.paths, git)
    state, root, ctx_head = open_project(a, a.paths)

    def project_of(it):
        if state is None:
            return None
        return state, source.below(it["path"], root)
    antt = make_antt(a)
    ix = open_index(a)
    try:
        slow = [it for it in items if languages.adapter_for(it["path"]) is not languages.pyadapter]       # read here, many files to a start
        languages.prepare(slow)
        jobs = 1 if antt is not None or state is not None else max(1, min(a.jobs, len(items) - len(slow), os.cpu_count() or 1))
        modules = {}
        if jobs > 1:
            import concurrent.futures
            import multiprocessing
            with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("spawn")) as pool:
                recs = list(pool.map(_work, [it for it in items if it not in slow])) + [analyse(it)[0] for it in slow]
        else:
            recs = []
            for it in items:
                rec, m = analyse(it, antt, keep=ix is not None and a.similar > 0, project=project_of(it))
                recs.append(rec)
                modules[it["path"]] = m
        by_path = {it["path"]: it for it in items}
        for rec in recs:
            m = modules.get(rec["path"])
            for f in rec["functions"]:
                f["index"] = index_block(ix, f)
                if f["index"].get("status") == "not found" and a.similar > 0 and ix is not None:
                    if m is None:                         # the file was read in a worker: parse it once more here
                        m = modules[rec["path"]] = languages.module(languages.adapter_for(rec["path"]), by_path[rec["path"]]["data"], rec["path"])
                    add_similar(ix, f["index"], languages.adapter_for(rec["path"]), m, f["name"], a.similar)
        files = sorted(recs + others, key=lambda r: r["path"])
        if a.brief:
            for rec in files:
                dropped = [f for f in rec["functions"] if not f["sites"] and f["index"].get("status") in ("not found", "no index configured")]
                if dropped:
                    rec["functions"] = [f for f in rec["functions"] if f not in dropped]
                    rec["left_out"] = len(dropped)
                for f in rec["functions"]:
                    for s in f["sites"]:
                        s["local"].pop("assumptions", None)
        doc = base_doc("check")
        doc["header"] = {**judgement(antt), "scope": SCOPE if state is None else SCOPE_PROJECT, "context": ctx_head,
                         "index": index_header(ix), "diff": diff_head, "jobs": jobs}
        doc["files"] = files
        doc["summary"] = summary(files, time.perf_counter() - t0)
        doc["exit"] = verdict(files, a.fail_on or [])
        return doc, doc["exit"]["code"]
    finally:
        if antt is not None:
            antt.close()


def summary(files, seconds):
    by, ixs, sites, guessed, fns = {}, {}, 0, 0, 0
    for rec in files:
        for f in rec["functions"]:
            fns += 1
            st = (f.get("index") or {}).get("status")
            ixs[st] = ixs.get(st, 0) + 1
            for s in f["sites"]:
                sites += 1
                by[s["status"]] = by.get(s["status"], 0) + 1
                guessed += bool(s.get("guessed"))
    order = lambda d, keys: {k: d[k] for k in keys if k in d}
    return {"files": len(files), "files_by_status": _count(r["status"] for r in files), "functions": fns + sum(r.get("left_out", 0) for r in files),
            "sites": sites, "by_status": order(by, report.SITE_STATUSES), "guessed": guessed,
            "index_by_status": order(ixs, report.INDEX_STATUSES), "seconds": round(seconds, 3)}


def _count(xs):
    out = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


def verdict(files, fail_on):
    """The exit status for an agent. Without --fail-on it is 0 whatever was found."""
    sites = [s for rec in files for f in rec["functions"] for s in f["sites"]]
    bad_files = sum(rec["status"] not in ("ok", "deleted") for rec in files)
    reasons = {}
    if "unknown" in fail_on:
        reasons["sites unknown or not tried"] = sum(s["status"] in ("unknown", "not tried") for s in sites)
    if "unvalidated" in fail_on:
        reasons["sites with an obligation that are neither validated nor proved (local)"] = sum(
            s["status"] not in ("validated", "proved (local)", "no obligation") for s in sites)
        reasons["files that were not checked"] = bad_files
    if "guessed" in fail_on:
        reasons["sites whose result rests on a guessed assumption"] = sum(bool(s.get("guessed")) for s in sites)
    failed = any(reasons.values())
    return {"code": info.EXIT_FAIL_ON if failed else info.EXIT_OK, "fail_on": list(fail_on), "reasons": reasons}


def target(spec, git):
    """PATH::FUNCTION -> (item, module, the function's description)."""
    path, sep, name = spec.rpartition("::")
    if not sep or not path or not name:
        raise UsageError(f"{spec!r}: expected PATH::FUNCTION, such as pkg/mod.py::Class.method")
    if not os.path.isfile(source.longpath(path)):
        raise UsageError(f"{path}: no such file")
    a = languages.adapter_for(path)
    if a is None:
        raise UsageError(f"{path}: {languages.UNSUPPORTED}")
    got = source.load(path, git)
    item = {"path": source.shown(path), "data": got.data, "eol": got.eol, "note": got.note}
    try:
        m = languages.module(a, got.data, path)
    except a.SourceError as e:
        raise UsageError(f"{path}: {e}") from None
    found = m.find(name)
    if len(found) != 1:
        names = ", ".join(d["qualname"] for d in (found or m.functions)[:20])
        raise UsageError(f"{path} has {'no' if not found else len(found)} function{'' if not found else 's'} named {name!r}; "
                         f"{'it has' if not found else 'give one of'}: {names}")
    return item, m, found[0]


def words(s):
    """One site in plain words, for `explain`."""
    local = s["local"]
    n = len(local.get("assumptions", ()))
    rests = "no assumption" if not n else f"{n} assumption(s), the worst of them {local.get('grade')}"
    plan = f"a proof plan of {local['plan']['theorems']} theorem(s)" if local.get("plan") else "a plan"
    if local["status"] == "proved (local)":
        text = f"AnTT accepted the proof on this machine; it rests on {rests}"
    elif local["status"] == "planned" and local.get("moved_to_caller"):
        text = (f"the helper has {plan} that moves the condition to the caller: it holds if every caller gives "
                f"{' and '.join(local['preconditions'])}" + (f" (it can be met: for example {local['satisfiable_by']})" if local.get("satisfiable_by") else "")
                + f"; the plan rests on {rests}; no kernel has judged it")
    elif local["status"] == "planned":
        text = f"the helper has {plan} that would rest on {rests}; no kernel has judged it"
    elif local["status"] == "no obligation":
        text = "nothing has to be proved here" + (f", under {rests}" if n else "")
    elif local["status"] == "not tried":
        text = f"not tried: {local.get('reason')}; this is not the same as unknown"
    else:
        text = f"no proof plan: what is missing is {local.get('reason') or 'not known'}"
    if s["status"] == "validated":
        ix = s["index"]
        text = (f"the index holds a checker's result for exactly this code: {ix['result']}"
                + (" to the caller" if ix["result"] == "moved" else "") + f", {report.grade_words(ix['grade'], ix['guessed'])}"
                + f" (classes: {', '.join(ix['classes']) or 'none'}), in a context that was not compared with yours. Locally: {text}")
    return text


def cmd_explain(a):
    git = source.Git()
    item, m, d = target(a.target, git)
    antt = make_antt(a)
    ix = open_index(a)
    try:
        state, root, ctx_head = open_project(a, [item["path"]])
        project = None
        if state is not None:
            project = state, source.below(item["path"], root)
        rec, _ = analyse(item, antt, detail=True, only={d["qualname"]}, project=project)
        f = rec.pop("functions")[0]
        f["index"] = index_block(ix, f)
        for s in f["sites"]:
            s["words"] = words(s)
        doc = base_doc("explain")
        doc["header"] = {**judgement(antt), "scope": SCOPE if state is None else SCOPE_PROJECT, "context": ctx_head, "index": index_header(ix)}
        doc["file"] = rec
        doc["function"] = f
        return doc, info.EXIT_OK
    finally:
        if antt is not None:
            antt.close()


def cmd_lookup(a):
    h = a.hash.lower().strip()
    if len(h) < 12 or len(h) > 64 or any(c not in "0123456789abcdef" for c in h):
        raise UsageError(f"{a.hash!r}: a core-tree hash is 64 hex digits; at least the first 12 are needed")
    ix = open_index(a)
    doc = base_doc("lookup")
    doc["header"] = {"index": index_header(ix)}
    doc["hash"] = h
    if ix is None:
        doc["index"], doc["records"] = {"status": "no index configured"}, []
        return doc, info.EXIT_OK
    if len(h) < 64:
        found, bad = ix.resolve(h)
        if bad:
            doc["index"], doc["records"] = bad, []
            return doc, info.EXIT_OK
        if len(found) > 1:
            raise UsageError(f"{h} is the start of {len(found)} hashes of the index: give more digits")
        if not found:
            doc["index"], doc["records"] = {"status": "not found", "validations": []}, []
            return doc, info.EXIT_OK
        h = doc["hash"] = found[0].hex()
    doc["index"] = ix.lookup(bytes.fromhex(h))
    doc["records"], bad = ix.records(bytes.fromhex(h))
    if bad and doc["index"].get("status") == "not found":
        doc["index"] = bad
    doc["header"] = {"index": index_header(ix)}
    return doc, info.EXIT_OK


def cmd_similar(a):
    git = source.Git()
    item, m, d = target(a.target, git)
    ix = open_index(a)
    adapter = languages.adapter_for(item["path"])
    doc = base_doc("similar")
    doc["header"] = {"index": index_header(ix)}
    doc["file"] = {"path": item["path"], "language": adapter.LANGUAGE, "blob": source.blob_hash(item["data"]), "eol": item["eol"]}
    doc["function"] = adapter.identity(d)
    if ix is None:
        doc["index"] = {"status": "no index configured", "similar": []}
        return doc, info.EXIT_OK
    blk = ix.lookup(d["hash"], language=adapter.LANGUAGE)
    got, bad = ix.similar({"hash": d["hash"], "shape": d["shape"], "feats": adapter.features(d), "nodes": d["nodes"], "language": adapter.LANGUAGE}, a.top)
    if bad:
        blk = {**bad, "similar": []}
    else:
        blk["similar"] = got
    doc["index"] = blk
    doc["header"] = {"index": index_header(ix)}
    return doc, info.EXIT_OK


def cmd_version(a):
    return base_doc("version"), info.EXIT_OK


def cmd_selftest(a):
    from . import selftest
    doc = selftest.run()
    doc["tool"] = tool()
    return doc, (info.EXIT_OK if doc["ok"] else info.EXIT_INTERNAL)


# ---------------------------------------------------------------- the command line

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print one JSON document (UTF-8) in place of the short text")
    ixs = argparse.ArgumentParser(add_help=False)
    ixs.add_argument("--index", metavar="DIR_OR_URL", help=f"the validated-code index: a folder or an http(s) URL of the static layout (default: ${info.ENV_INDEX}; none)")
    ixs.add_argument("--no-cache", action="store_true", help="do not read or write the on-disk cache of an http(s) index")
    ixs.add_argument("--timeout", type=float, default=10.0, metavar="SECONDS", help="for one request to an http(s) index (default 10)")
    kern = argparse.ArgumentParser(add_help=False)
    kern.add_argument("--antt", metavar="PATH", help="an antt binary: proof plans are sent to it, and only its yes is `proved (local)`")
    kern.add_argument("--rattle", metavar="DIR", help=f"a checkout of Rattle, for the libraries that the proofs import (default: ${info.ENV_RATTLE}, or found above the binary)")
    proj = argparse.ArgumentParser(add_help=False)
    proj.add_argument("--project", nargs="?", const="auto", metavar="ROOT",
                      help="check with the project around each function: the Python files below ROOT (without ROOT: the nearest folder above with a "
                           "pyproject.toml, setup.py or setup.cfg, else the top of the git repository). Default: each function alone in its module")
    proj.add_argument("--typeshed", metavar="DIR", help=f"with --project: a checkout of typeshed whose stubs are read as claims (default: ${info.ENV_TYPESHED}; none. Not bundled)")
    p = Parser(prog=info.NAME, description="Check functions (Python, Go, Java, Kotlin, C) against a validated-code index and with a local helper, and keep several agents "
               "that work on one code base from colliding (deps, impact, claim, merge-check, guard). Nothing is run or imported: files are parsed only.")
    sub = p.add_subparsers(dest="command", parser_class=Parser, metavar="COMMAND")
    c = sub.add_parser("check", parents=[common, ixs, kern, proj], help="files, folders or a git diff: identity, index lookup and local findings per function")
    c.add_argument("paths", nargs="*", metavar="PATH")
    c.add_argument("--diff", metavar="REV", help="only functions whose core-tree hash changed against REV (working tree, untracked files included)")
    c.add_argument("--staged", action="store_true", help="only functions whose core-tree hash changed in the staged version against HEAD")
    c.add_argument("--similar", type=int, default=3, metavar="N", help="for a function that the index does not have: up to N similar ones, marked as such (default 3; 0: none)")
    c.add_argument("--fail-on", action="append", choices=FAIL_ON, help="exit 1 if the condition holds; may be given more than once")
    c.add_argument("--jobs", type=int, default=1, metavar="N", help="worker processes, one file each (started with `spawn`; default 1)")
    c.add_argument("--brief", action="store_true", help="leave out functions without sites that the index does not know, and the texts of assumptions")
    c.set_defaults(run=cmd_check)
    e = sub.add_parser("explain", parents=[common, ixs, kern, proj], help="one function in detail: PATH::FUNCTION")
    e.add_argument("target", metavar="PATH::FUNCTION")
    e.set_defaults(run=cmd_explain)
    lk = sub.add_parser("lookup", parents=[common, ixs], help="what the index holds for one core-tree hash")
    lk.add_argument("hash", metavar="HASH")
    lk.set_defaults(run=cmd_lookup)
    s = sub.add_parser("similar", parents=[common, ixs], help="functions of the index that are like PATH::FUNCTION (never a validation)")
    s.add_argument("target", metavar="PATH::FUNCTION")
    s.add_argument("--top", type=int, default=5, metavar="N")
    s.set_defaults(run=cmd_similar)
    v = sub.add_parser("version", parents=[common], help="the version, the tool hash and the hash of the lowering rules")
    v.set_defaults(run=cmd_version)
    t = sub.add_parser("self-test", parents=[common], help="a fixed sample with known results; prints the sample hash that every platform must agree on")
    t.set_defaults(run=cmd_selftest)
    from . import multi
    more = dict(epilog=multi.epilog(), formatter_class=argparse.RawDescriptionHelpFormatter)
    nc = argparse.ArgumentParser(add_help=False)
    nc.add_argument("--no-cache", action="store_true", help="do not read or write the cache of dependency records")
    who = argparse.ArgumentParser(add_help=False)
    who.add_argument("--agent", metavar="LABEL", help=f"the label of the agent that runs this (default: ${info.ENV}_AGENT, then `git config {info.NAME}.agent`)")
    who.add_argument("--no-refs", action="store_true", help="read claims from the working tree only, not from the other branches of this clone")
    d = sub.add_parser("deps", parents=[common, nc], help="what PATH::FUNCTION reads, and who reads it, with the hashes", **more)
    d.add_argument("target", metavar="PATH::FUNCTION")
    d.add_argument("--project", metavar="ROOT", help="the Python files below ROOT in place of the git repository's working tree")
    d.set_defaults(run=multi.cmd_deps)
    i = sub.add_parser("impact", parents=[common, nc], help="what the current change writes, which interfaces it changes, what that invalidates, and the results after rechecking", **more)
    i.add_argument("--diff", metavar="REV", help="the working tree against REV")
    i.add_argument("--staged", action="store_true", help="the staged version against HEAD")
    i.add_argument("--worktree", action="store_true", help="the working tree against HEAD (the default)")
    i.add_argument("--fail-on", action="append", choices=("worse", "readers", "cannot-tell"), help="exit 1 if the condition holds; may be given more than once")
    i.set_defaults(run=multi.cmd_impact)
    mc = sub.add_parser("merge-check", parents=[common, nc, kern], help="write, dependency and semantic conflicts between two changes of one base, without touching the working tree", **more)
    mc.add_argument("revs", nargs="*", metavar="REV", help="BASE A B; or with --into: the branch to merge (default HEAD)")
    mc.add_argument("--into", metavar="TARGET", help="my branch against TARGET: the base is their merge base")
    mc.add_argument("--fail-on", action="append", choices=("conflict", "cannot-tell"), help="exit 1 if the condition holds; may be given more than once")
    mc.set_defaults(run=multi.cmd_merge_check)
    cl = sub.add_parser("claim", parents=[common, nc, who], help="declare what you are about to change: a small JSON file under .rtcheck/claims/", **more)
    cl.add_argument("targets", nargs="+", metavar="TARGET", help="PATH::FUNCTION, a file (all of it), or a folder (every Python file below it)")
    cl.add_argument("--interface", choices=("stays", "changes", "unspecified"), default="unspecified", help="whether the interfaces of the targets will change (default: unspecified)")
    cl.add_argument("--intent", metavar="TEXT", help="one line on what the change is for")
    cl.add_argument("--base", metavar="REV", help="the commit the work starts from (default HEAD)")
    cl.add_argument("--force", action="store_true", help="write the claim although it collides, and record which claims it overrides")
    cl.add_argument("--stage", action="store_true", help="`git add` the claim file (nothing is committed)")
    cl.set_defaults(run=multi.cmd_claim)
    rl = sub.add_parser("release", parents=[common, nc, who], help="mark claims as released (or delete their files)")
    rl.add_argument("ids", nargs="*", metavar="ID")
    rl.add_argument("--all", action="store_true", help="every open claim of the agent")
    rl.add_argument("--delete", action="store_true", help="remove the file instead of marking it (other branches may still hold the open copy)")
    rl.set_defaults(run=multi.cmd_release)
    cs = sub.add_parser("claims", parents=[common, nc, who], help="the claims, with staleness and the collisions between them", **more)
    cs.add_argument("--all", action="store_true", help="released claims too")
    cs.set_defaults(run=multi.cmd_claims)
    g = sub.add_parser("guard", parents=[common, nc, who], help="for a pre-commit hook or CI: the staged change against the claims of others and against its own old results; exit 1 if blocked", **more)
    g.set_defaults(run=multi.cmd_guard)
    ty = sub.add_parser("types", parents=[common, kern], help="Rattle types in Python, Java and Kotlin: every value of a type with a condition must meet it, and a function that has one is covered whole")
    ty.add_argument("paths", nargs="*", metavar="PATH")
    ty.set_defaults(run=typed.cmd_types)
    go = sub.add_parser("go", parents=[kern], help="go build (test, run, install) where a value that is not shown to meet its Rattle type stops the build; `go setup`: for plain `go build`")
    go.add_argument("args", nargs=argparse.REMAINDER, metavar="setup | build ...")
    go.set_defaults(run=gobuild.cmd_go)
    gj = sub.add_parser("go-judge", parents=[kern])        # what rattle-go calls: a package on standard input
    gj.set_defaults(run=gobuild.cmd_judge)
    hk = sub.add_parser("hook", parents=[common], help="install, show or uninstall a git pre-commit hook that runs `guard` (nothing is installed unless asked)")
    hk.add_argument("action", choices=("install", "show", "uninstall"))
    hk.add_argument("--agent", metavar="LABEL", help="bake this agent label into the hook")
    hk.add_argument("--tool", metavar="PATH", help="the zipapp that the hook calls (default: the file that is running now)")
    hk.add_argument("--python", metavar="NAME", help="the interpreter of the hook's first line (default: python3; python on Windows)")
    hk.add_argument("--force", action="store_true", help="replace a pre-commit hook that this tool did not write")
    hk.set_defaults(run=multi.cmd_hook)
    return p


def error_doc(kind, message, trace=None):
    doc = base_doc("error")
    doc["error"] = {"kind": kind, "message": message, **({"traceback": trace} if trace else {})}
    return doc


def main(argv=None, stdout=None, stderr=None):
    """Run one command. Returns the exit status. stdout, stderr: streams for the tests (default: the process's)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    as_json = "--json" in argv
    put = lambda doc, to: report.write(report.to_bytes(doc) if as_json else report.human(doc).encode("utf-8", "backslashreplace"), to)
    try:
        info.seed_rules()
        a = parser().parse_args(argv)
        if not a.command:
            raise UsageError("a command is needed: check, explain, lookup, similar, deps, impact, claim, release, claims, merge-check, guard, hook, version, self-test (--help lists them)")
        doc, code = a.run(a)
        report.guard(doc)
        put(doc, stdout)
        return code
    except BrokenPipeError:                               # the reader went away (`| head`): not a failure of the tool
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return info.EXIT_OK
    except UsageError as e:
        doc = error_doc("usage", str(e))
        if as_json:
            put(doc, stdout)
        report.write(f"{info.NAME}: {e}\n".encode("utf-8", "backslashreplace"), stderr)
        return info.EXIT_USAGE
    except KeyboardInterrupt:
        raise
    except Exception as e:                                # the tool failed: say how, in the form that was asked for
        trace = traceback.format_exc().splitlines()
        doc = error_doc("internal", f"{type(e).__name__}: {e}", trace[-12:])
        if as_json:
            put(doc, stdout)
        report.write(f"{info.NAME}: internal error: {type(e).__name__}: {e}\n".encode("utf-8", "backslashreplace"), stderr)
        return info.EXIT_INTERNAL
