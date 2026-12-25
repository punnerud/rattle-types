"""What two versions of a code base did to each other's ground: the comparisons behind `impact`, `merge-check`,
`claim` and `guard`. Everything here works on the records of context.State; nothing is parsed.

Three kinds of conflict between two changes A and B of one base:

  write        both wrote the same function: its own tree (or its code) differs from the base's in both, and not
               to the same result. Also: both rebound the same module-level name or class attribute otherwise
  dependency   one changed an interface (context.py: an item's hash, a unit's checked interface, a module's
               top-level code) that a function which the other wrote or added reads. Through a resolved read it
               is a conflict; through a read that the records cannot resolve it is `cannot tell`
  semantic     in the merge result a checking result is worse than in the side that the code came from
               (multi.py: only functions whose key is new in the merge result are checked again)
"""
import json
import os
import secrets
import time

from . import gitio, info, source
from .context import leaf
from .source import UsageError

GOOD, BAD = ("validated", "proved (local)", "planned", "no obligation"), ("unknown", "not tried")


def outer(fid):
    return fid.split(".<locals>.")[0]


def fn_changes(old, new):
    """{function id: {"change": changed | added | removed, "tree_changed", "code_changed"}}. A function is changed
    if its own checking tree or its code differs; layout, comments, its place in the file and a docstring are in
    neither."""
    out, fo, fn = {}, old.functions, new.functions
    for fid in fo.keys() | fn.keys():
        a, b = fo.get(fid), fn.get(fid)
        if a is None:
            out[fid] = {"change": "added"}
        elif b is None:
            out[fid] = {"change": "removed"}
        elif a["own"] != b["own"] or a["code"] != b["code"]:
            out[fid] = {"change": "changed", "tree_changed": a["own"] != b["own"], "code_changed": a["code"] != b["code"]}
    return out


def interface_words(a, b):
    """(what changed in an item's interface, in words; a note if existing readers are likely unaffected)."""
    if a["kind"] != b["kind"]:
        return [f"{a['kind']} became {b['kind']}"], None
    sa, sb = a.get("sig"), b.get("sig")
    if sa and sb:
        w, note = [], None
        na, nb = [p[0] for p in sa["params"]], [p[0] for p in sb["params"]]
        added, removed = [n for n in nb if n not in na], [n for n in na if n not in nb]
        if removed:
            w.append("parameters removed: " + ", ".join(removed))
        if added:
            w.append("parameters added: " + ", ".join(added))
        if [n for n in na if n in nb] != [n for n in nb if n in na]:
            w.append("parameter order")
        if {p[0]: p[1] for p in sa["params"] if p[0] in nb} != {p[0]: p[1] for p in sb["params"] if p[0] in na}:
            w.append("parameter kinds (positional, keyword-only, starred)")
        if {k: v for k, v in sa["defaults"].items() if k in nb} != {k: v for k, v in sb["defaults"].items() if k in na}:
            w.append("default values")
        if sa["declared"] != sb["declared"]:
            w.append("declared types")
        if sa["decorators"] != sb["decorators"]:
            w.append("decorators")
        if (sa["async"], sa["generator"]) != (sb["async"], sb["generator"]):
            w.append("async or generator")
        if w == ["parameters added: " + ", ".join(added)]:
            kinds = {p[0]: p[1] for p in sb["params"]}
            tail = nb[len(nb) - len(added):] == added or all(kinds[n] in ("kwonly", "kwstar", "star") for n in added)
            if tail and all(n in sb["defaults"] or kinds[n] in ("star", "kwstar") for n in added) and not any(p[1] in ("star", "kwstar") for p in sa["params"]):
                note = "the added parameters come last and have defaults: calls written for the old signature still bind"
        return w or ["signature"], note
    w = {"value": ["value"], "class": ["bases, keywords or decorators of the class"], "import": ["what the name is imported from"],
         "class attribute": ["value"], "def": ["definitions of the name"], "method": ["definitions of the name"]}.get(a["kind"], ["bindings"])
    if a.get("bindings") != b.get("bindings"):
        w = [f"bound {b.get('bindings')} time(s), was {a.get('bindings')}"]
    if b.get("open") and not a.get("open"):
        w = w + ["may now be rebound"]
    return w, None


def item_changes(old, new):
    """{item: {"kind", "change": [words], "note"?, "path", "line", "old", "new"}} of the interfaces that are changed or
    gone. An added item is not listed: nothing of the old version could read it. A module is the item `module:`."""
    out, oi, ni = {}, old.items, new.items
    fo, fn = old.load().rec["faces"], new.load().rec["faces"]
    for iid, a in oi.items():
        b = ni.get(iid)
        if b is None:
            out[iid] = {"kind": a["kind"], "change": ["removed"], "path": a["path"], "line": a["line"], "old": a["hash"], "new": None}
            continue
        words, note = interface_words(a, b) if a["hash"] != b["hash"] else ([], None)
        x, y = fo.get(iid), fn.get(iid)
        face = bool(x and y and x["digest"] != y["digest"])
        if face and not any(w.startswith("parameter") for w in words):
            words.append(f"checked result: {x['status']} {x['kind']} became {y['status']} {y['kind']}" if (x["status"], x["kind"]) != (y["status"], y["kind"])
                         else "checked result: the facts of its returns (length, bounds, freshness or what they rest on)")
            note = None
        if words:
            out[iid] = {"kind": a["kind"], "change": words, "path": b["path"], "line": b["line"], "old": a["hash"], "new": b["hash"],
                        **({"note": note} if note else {}),
                        **({"checked_interface": {"old": x["digest"], "new": y["digest"]}} if face else {})}
    om, nm = old.modules, new.modules
    for m, a in om.items():
        b = nm.get(m)
        if b is None:
            out[f"{m}:"] = {"kind": "module", "change": ["removed"], "path": a["path"], "line": 0, "old": a["gateway"], "new": None}
            continue
        words = (["top-level code that runs at import"] if a["effects"] != b["effects"] else []) + (["names that may be rebound"] if a["open"] != b["open"] else [])
        if words:
            out[f"{m}:"] = {"kind": "module", "change": words, "path": b["path"], "line": 0, "old": a["gateway"], "new": b["gateway"]}
    return out


def module_of(state, fid):
    return state.load().rec["files"][state.functions[fid]["path"]]["module"]


def edge(state, fid, iid, mod=None):
    """(strength, how) of the read of an item by a function of a state, or None: `resolved`, or `cannot tell`."""
    fr = state.functions[fid]
    if iid == fr.get("item"):
        return None
    mod = mod or module_of(state, fid)
    imod = iid.partition(":")[0]
    near = imod == mod or imod in state.modules.get(mod, {}).get("imports", ())
    if "reads" not in fr:
        if fr.get("nested"):
            return None                                       # its reads are its outer function's
        return ("cannot tell", "no read record: the function is defined more than once, or is not at the top of its module or class") if near else None
    if iid.endswith(":"):
        if imod == mod or imod in fr.get("modules", ()):
            return "cannot tell", "it reads names of this module, and what the module's top-level code does is not followed"
        return None
    if iid in fr["reads"]:
        return "resolved", fr["reads"][iid]
    if iid in fr.get("calls", ()):
        return "resolved", "call"
    if leaf(iid) in fr.get("members", ()):
        return "cannot tell", f"`.{leaf(iid)}` is read through something that is not resolved (an object of unknown class, or a star import)"
    if fr.get("dynamic") and near:
        return "cannot tell", f"the function uses {', '.join(fr['dynamic'])}"
    return None


def readers_of(state, iid):
    """([(function id, how)] resolved, [(function id, why)] cannot tell) of one item over a whole state."""
    by, mem = state.readers()
    fns = state.functions
    resolved = {fid: (fns[fid].get("reads") or {}).get(iid) or "call" for fid in by.get(iid, ()) if fns[fid].get("item") != iid}
    cannot = {}
    cands = set(mem.get(leaf(iid), ())) if not iid.endswith(":") else set()
    for fid, fr in fns.items():
        if fid in resolved:
            continue
        if fid in cands or fr.get("dynamic") or "reads" not in fr or iid.endswith(":"):
            got = edge(state, fid, iid)
            if got and got[0] == "cannot tell":
                cannot[fid] = got[1]
    return sorted(resolved.items()), sorted(cannot.items())


def compare_sites(old, new):
    """What became of the sites of one function: matched by kind, text and order among equals (lines move).
    {"worse": [...], "better": [...], "moved": [...], "same": n, "new": [...], "gone": n}."""
    def keyed(sites):
        seen, out = {}, {}
        for s in sites:
            k = (s["kind"], s["text"])
            seen[k] = seen.get(k, 0) + 1
            out[(*k, seen[k])] = s
        return out
    a, b = keyed(old), keyed(new)
    out = {"worse": [], "better": [], "moved": [], "same": 0, "new": [], "gone": len(set(a) - set(b))}
    for k, s in b.items():
        o = a.get(k)
        row = {"kind": s["kind"], "line": s["line"], "text": s["text"], "new": s["status"], **({"reason": s["reason"]} if s.get("reason") else {})}
        if o is None:
            out["new"].append(row)
        elif o["status"] in GOOD and s["status"] in BAD:
            out["worse"].append({**row, "old": o["status"]})
        elif o["status"] in BAD and s["status"] in GOOD:
            out["better"].append({**row, "old": o["status"]})
        elif s.get("moved_to_caller") and not o.get("moved_to_caller") and o["status"] in GOOD:
            out["moved"].append({**row, "old": o["status"], "preconditions": s.get("preconditions", [])})
        else:
            out["same"] += 1
    return out


# ---------------------------------------------------------------- claims

CLAIM_FORMAT = 1
INTERFACE = ("stays", "changes", "unspecified")


def now():
    t = os.environ.get(info.ENV + "_TEST_TIME")                # the tests fix the clock
    return t or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def agent_label(a, repo):
    """The label of the agent that runs the tool: --agent, the environment, or `git config rtcheck.agent`."""
    return getattr(a, "agent", None) or os.environ.get(info.ENV + "_AGENT") or repo.config(f"{info.NAME}.agent")


def claim_dir(repo):
    return os.path.join(repo.top, *gitio.CLAIMS.split("/"))


def parse_claim(data, where):
    try:
        c = json.loads(data.decode("utf-8"))
        if not isinstance(c, dict) or c.get("format") != CLAIM_FORMAT or not isinstance(c.get("id"), str) or not isinstance(c.get("targets"), list):
            raise ValueError("not a claim of format 1")
        c.setdefault("files", [])
        return c
    except (ValueError, UnicodeError) as e:
        return {"broken": f"{where}: {e}"}


def load_claims(repo, refs=True, limit=64):
    """({id: claim}, [problems]). A claim is read from the working tree and, with refs, from every local and
    remote-tracking branch (`git ls-tree`: nothing is checked out). Each carries `seen_in`. A claim that any copy
    marks as released is released: a release reaches the others when its branch does."""
    out, problems = {}, []

    def take(c, where):
        if "broken" in c:
            problems.append(c["broken"])
            return
        have = out.setdefault(c["id"], {**c, "seen_in": []})
        have["seen_in"].append(where)
        if c.get("released") and not have.get("released"):
            have["released"] = c["released"]
    d = claim_dir(repo)
    if os.path.isdir(d):
        for name in sorted(os.listdir(d)):
            if name.endswith(".json"):
                try:
                    take(parse_claim(source.read_bytes(os.path.join(d, name)), f"{gitio.CLAIMS}/{name}"), "working tree")
                except OSError as e:
                    problems.append(f"{gitio.CLAIMS}/{name}: {e.strerror or e}")
    if refs:
        code, raw, _ = repo.git.run("for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads", "refs/remotes")
        seen, todo = {}, []
        for line in (gitio.text(raw).splitlines() if code == 0 else [])[:limit]:
            sha, _, ref = line.partition(" ")
            if sha in seen:
                seen[sha].append(ref)
                continue
            seen[sha] = [ref]
            code, _, _ = repo.git.run("cat-file", "-e", f"{sha}:{gitio.CLAIMS}")
            if code == 0:
                for path, blob in repo.tree(sha, gitio.CLAIMS).items():
                    if path.endswith(".json"):
                        todo.append((blob, path, sha))
        data = repo.blobs(b for b, _, _ in todo)
        for blob, path, sha in todo:
            take(parse_claim(data[blob], f"{seen[sha][0]}:{path}"), seen[sha][0])
    return out, problems


def expand_targets(specs, state, repo, cwd):
    """(function targets, whole files) of the TARGET arguments of `claim`: PATH::FUNCTION, a file (every function
    in it, and whatever is added to it), or a folder (every Python file below it)."""
    fns, files = {}, []
    paths = sorted(state.load().rec["files"])
    for spec in specs:
        path, sep, name = spec.rpartition("::")
        path = path if sep else spec
        rel = source.below(os.path.join(cwd, path), repo.top)
        if rel is None:
            raise UsageError(f"{spec}: not inside the repository {repo.top}")
        if sep:
            hits = [fid for fid, fr in state.functions.items() if fr["path"] == rel and (fr["name"] == name or fr["name"].endswith("." + name))]
            exact = [fid for fid in hits if state.functions[fid]["name"] == name]
            hits = exact or hits
            if len(hits) != 1:
                have = ", ".join(fr["name"] for fr in state.functions.values() if fr["path"] == rel)[:300]
                raise UsageError(f"{spec}: {'no' if not hits else len(hits)} function(s) of that name in {rel}" + (f"; it has: {have}" if have else " (no such Python file in the working tree)"))
            fns[hits[0]] = state.functions[hits[0]]
        else:
            below = [p for p in paths if p == rel or not rel or p.startswith(rel.rstrip("/") + "/")]
            if not below:
                raise UsageError(f"{spec}: no Python file of the working tree is at or below it")
            files += below
            for fid, fr in state.functions.items():
                if fr["path"] in below and not fr.get("nested"):
                    fns[fid] = fr
    targets = [{"path": fr["path"], "function": fr["name"], **({"item": fr["item"]} if fr.get("item") else {}), "hash": fr["hash"], "own": fr["own"]}
               for fid, fr in sorted(fns.items())]
    return targets, sorted(set(files))


def new_claim(agent, base, targets, files, interface, intent, given):
    return {"format": CLAIM_FORMAT, "id": secrets.token_hex(8), "agent": agent, "created": now(), "base": base, "intent": intent or "",
            "interface": interface, "given": list(given), "targets": targets, "files": files}


def write_claim(repo, c):
    d = claim_dir(repo)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, c["id"] + ".json")
    body = {k: v for k, v in c.items() if k != "seen_in"}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:                 # LF on every platform: the same bytes in every clone
        f.write(json.dumps(body, indent=1, sort_keys=True, ensure_ascii=True) + "\n")
    os.replace(tmp, path)
    return f"{gitio.CLAIMS}/{c['id']}.json"


def claim_fids(c):
    return {f"{t['path']}::{t['function']}" for t in c["targets"]}


def collisions(mine, others, state):
    """[{"kind": write | dependency | cannot tell | possible, ...}] of one claim against the claims of others, from
    the dependency records of a state (the working tree's).

    write        the same function, or a function in a file that the other claims whole
    dependency   one claim says its interface WILL change, and a function of the other reads that interface
                 through a resolved read
    cannot tell  the same through a read that is not resolved
    possible     as dependency, where the claim that may change the interface did not say whether it will"""
    out = []
    my_fids, my_files = claim_fids(mine), set(mine.get("files", ()))
    for o in others:
        fids, files = claim_fids(o), set(o.get("files", ()))
        both = sorted((my_fids & fids) | {f for f in my_fids if f.partition("::")[0] in files} | {f for f in fids if f.partition("::")[0] in my_files})
        both = [f for f in both if not state.functions.get(f, {}).get("nested")]
        whole = sorted(my_files & files)
        if both or whole:
            out.append({"kind": "write", "with": o["id"], "agent": o["agent"], "functions": both[:50], "functions_in_all": len(both), "files": whole,
                        "do": f"split the work with {o['agent']}, or wait until that claim is released; --force writes the claim anyway"})
        for changer, reader in ((mine, o), (o, mine)):
            if changer.get("interface") == "stays":
                continue
            items = {t["item"] for t in changer["targets"] if t.get("item")}
            found = {}
            for fid in sorted(claim_fids(reader) - claim_fids(changer)):
                if fid not in state.functions:
                    continue
                for iid in sorted(items):
                    got = edge(state, fid, iid)
                    if got:
                        found.setdefault(got[0], []).append({"function": fid, "reads": iid, "how": got[1]})
            for strength, edges in found.items():
                kind = "cannot tell" if strength == "cannot tell" else "dependency" if changer.get("interface") == "changes" else "possible"
                out.append({"kind": kind, "with": o["id"], "agent": o["agent"], "interface_changed_by": changer["agent"], "read_by": reader["agent"],
                            "edges": edges[:50], "edges_in_all": len(edges),
                            "do": "agree on the new interface first, or let one claim finish before the other starts" if kind == "dependency"
                            else "say --interface stays or --interface changes on the claim that owns the interface" if kind == "possible"
                            else "the records cannot resolve these reads: look at them by hand"})
    return out


def staleness(c, repo, head_state, tree_state, head):
    """Why a claim may no longer describe the code: its base is not an ancestor of HEAD, or a target is not the code
    that was claimed."""
    why = []
    anc = repo.is_ancestor(c["base"], head) if head and c.get("base") else None
    if c.get("base") and anc is None:
        why.append("its base commit is not in this repository")
    elif anc is False:
        why.append("its base commit is not an ancestor of HEAD")
    gone = changed_head = changed_tree = 0
    for t in c["targets"]:
        fid = f"{t['path']}::{t['function']}"
        h, w = head_state.functions.get(fid), tree_state.functions.get(fid)
        if w is None:
            gone += 1
        elif h is not None and h["own"] != t["own"]:
            changed_head += 1
        elif w["own"] != t["own"]:
            changed_tree += 1
    if gone:
        why.append(f"{gone} target(s) are no longer in the working tree")
    if changed_head:
        why.append(f"{changed_head} target(s) are not the code that was claimed: changed in HEAD since the claim (by the claimer or by someone else: a hash does not say who)")
    if changed_tree:
        why.append(f"{changed_tree} target(s) differ in the working tree from what was claimed (uncommitted work)")
    return why
