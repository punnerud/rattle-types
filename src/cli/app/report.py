"""What leaves the tool: the last guard on a document, the JSON bytes, and the short human form.

Output is UTF-8 whatever the console's code page is, with LF line ends on every platform: the bytes are written
to the binary stream below `sys.stdout`.
"""
import json
import sys

from . import info

SITE_STATUSES = ("validated", "proved (local)", "planned", "unknown", "not tried", "no obligation")
SETTLED = ("validated", "proved (local)", "planned")          # words that say something holds, and so must say under what
GRADES = ("none", "declared", "guessed")
INDEX_STATUSES = ("validated", "partly validated", "recorded", "not found", "index unreachable", "index error", "no index configured")
SIMILAR = "similar, not validated"
NOT_JUDGED = ("nothing was judged locally: AnTT, the proof checker, is not part of this tool and no --antt was given. "
              "`planned` is a proof plan that no kernel has judged; only `validated` (the index, for exactly this code) "
              "rests on a checker's yes")


def guard(doc):
    """The last check before anything is printed. A word that says something holds must say under which grade of
    assumption, a guessed grade must be flagged, nothing is `proved (local)` without a kernel, and a similar
    function carries its marker and no validity. Raises AssertionError: the tool then ends with status 3."""
    judged = bool((doc.get("header") or {}).get("judged_locally"))
    fns = [f for file in doc.get("files", ()) for f in file.get("functions", ())]
    if doc.get("function"):
        fns.append(doc["function"])
    for f in fns:
        for s in f.get("sites") or ():
            if s.get("status") not in SITE_STATUSES:
                raise AssertionError(f"{f.get('name')}: a site with the status {s.get('status')!r}")
            if s["status"] in SETTLED and (s.get("grade") not in GRADES or s.get("guessed") is not (s["grade"] == "guessed")):
                raise AssertionError(f"{f.get('name')}: a site is {s['status']} without the grade of its assumptions, or with a guessed grade that is not flagged")
            if s["status"] == "proved (local)" and not judged:
                raise AssertionError(f"{f.get('name')}: a site is proved (local) and no kernel was asked")
            if s["status"] == "validated" and (s.get("index") or {}).get("result") not in ("proved", "moved"):
                raise AssertionError(f"{f.get('name')}: a site is validated without an obligation of the index that says so")
        _guard_index(f.get("name"), f.get("index"))
    if doc.get("index"):
        _guard_index(doc.get("hash"), doc["index"])
    return doc


def _guard_index(name, blk):
    if blk is None:
        return
    if blk.get("status") not in INDEX_STATUSES:
        raise AssertionError(f"{name}: an index block with the status {blk.get('status')!r}")
    if blk["status"] in ("validated", "partly validated"):
        if blk.get("grade") not in GRADES or blk.get("guessed") is not (blk["grade"] == "guessed"):
            raise AssertionError(f"{name}: {blk['status']} without its grade, or with a guessed grade that is not flagged")
        if not blk.get("validations"):
            raise AssertionError(f"{name}: {blk['status']} without a row of the index")
    elif blk.get("validations"):
        if blk["status"] != "recorded":
            raise AssertionError(f"{name}: rows of the index under the status {blk['status']}")
    for r in blk.get("validations", ()):
        if r.get("grade") not in GRADES or r.get("guessed") is not (r["grade"] == "guessed"):
            raise AssertionError(f"{name}: a row without its grade, or with a guessed grade that is not flagged")
    for s in blk.get("similar", ()):
        if s.get("marker") != SIMILAR or {"validations", "grade", "result", "status"} & set(s):
            raise AssertionError(f"{name}: a similar function without its marker, or with a word about validity")


def to_bytes(doc):
    """One JSON document as UTF-8 bytes: sorted keys are not used (the order is the schema's), a lone surrogate
    from a file name becomes an escape, and the text ends with one LF."""
    return (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8", "backslashreplace")


def write(data, stream=None):
    stream = stream or sys.stdout
    raw = getattr(stream, "buffer", None)
    if raw is not None:
        stream.flush()
        raw.write(data)
        raw.flush()
    else:                                               # a text stream of a test
        stream.write(data.decode("utf-8"))


# ---------------------------------------------------------------- the human form

def grade_words(grade, guessed):
    if guessed or grade == "guessed":
        return "under GUESSED assumptions"
    return {"none": "with no assumption", "declared": "under declared or stated assumptions only"}.get(grade, "")


def tool_line(doc):
    t = doc["tool"]
    return f"{t['name']} {t['version']}  tool {t['tool_hash'][:12]}  rules {t['rules_hash'][:12]}  schema {doc['schema']}"


def header_lines(doc):
    h = doc.get("header") or {}
    out = [tool_line(doc)]
    if "judged_locally" in h:
        out.append(("JUDGED LOCALLY by AnTT: " + str((h.get("antt") or {}).get("path"))) if h["judged_locally"] else "NOTHING WAS JUDGED LOCALLY: `planned` is a plan that no kernel has judged")
    ix = h.get("index")
    if ix:
        out.append(f"index: {ix['state']}" + (f" ({ix['where']})" if ix.get("where") else "") + (f": {ix['detail']}" if ix.get("detail") else "")
                   + ("; built with OTHER lowering rules than this tool's" if ix.get("rules_match") is False else ""))
    c = h.get("context") or {}
    if c.get("mode") == "project":
        out.append(f"context: project {c['root']} ({c['root_from']}): {c['functions']} functions in {c['modules']} modules; typeshed: {c['typeshed'] or 'none'}")
    elif "context" in h:
        out.append("context: each function alone in its module (--project checks with the project around it)")
    if h.get("diff"):
        d = h["diff"]
        out.append(f"diff: {d['mode']}" + (f" against {d['rev']}" if d.get("rev") else "") + ": only functions whose core-tree hash changed")
    return out


def index_words(blk):
    if not blk:
        return ""
    s = blk["status"]
    if s in ("validated", "partly validated"):
        return f"index: {s} {grade_words(blk['grade'], blk['guessed'])}"
    return f"index: {s}"


def site_line(s):
    line = f"    {s['kind']:8} L{s['line']:<5} {s['status']}"
    if s["status"] in SETTLED or s["status"] == "no obligation" and s.get("guessed"):
        line += " " + grade_words(s.get("grade"), s.get("guessed"))
    local = s.get("local") or {}
    if s["status"] == "validated":
        line += f" (index: {s['index']['result']})" + ("; MOVED TO THE CALLER: it holds only if every caller meets the condition" if s.get("moved_to_caller") else "")
    elif s.get("moved_to_caller"):
        line += f"; MOVED TO THE CALLER: holds only if every caller gives {' and '.join(local.get('preconditions', []))}"
    if s["status"] in ("unknown", "not tried") and local.get("reason"):
        line += f": {local['reason']}"
    return line + (f"   `{s['text']}`" if s.get("text") else "")


def function_lines(f, every=False):
    blk = f.get("index") or {}
    sites = f.get("sites") or []
    if not every and not sites and blk.get("status") in (None, "not found", "no index configured", "recorded"):
        return []
    head = f"  {f['name']}  L{f['line']}-{f['end_line']}  hash {f['hash'][:16]}  {index_words(blk)}"
    ctx = f.get("context") or {}
    if ctx.get("mode") == "project":
        head += f"  [project context: {len(ctx.get('interfaces_used', ()))} interface(s) used]"
    elif ctx.get("why"):
        head += f"  [alone in its module: {ctx['why']}]"
    if f.get("diff"):
        head += f"  [{f['diff']['change']}" + ("" if f["diff"]["text_changed"] else ", its own text did not change") + "]"
    out = [head] + [site_line(s) for s in sites]
    for r in blk.get("validations", ()):
        out.append(f"    index row: {r['says']} (context {r['context'][:12]}, not compared with yours)")
    for s in blk.get("similar", ()):
        out.append(f"    {s['marker']}: {s['name']}  {s['path']}:{s['line']}-{s['end_line']}  score {s['score']:.2f}  {s['relation']}")
    if blk.get("detail") and blk.get("status") in ("index unreachable", "index error"):
        out.append(f"    index: {blk['detail']}")
    return out


def human(doc):
    cmd = doc.get("command")
    if doc.get("error"):
        return f"{info.NAME}: {doc['error']['kind']} error: {doc['error']['message']}\n"
    out = []
    if cmd == "version":
        t = doc["tool"]
        out = [tool_line(doc), f"built from commit {t.get('commit') or 'unknown'}" + (" (dirty: uncommitted changes in the bundled files)" if t.get("dirty") else "")
               + f"; {t.get('source')}", f"python {t['python']} on {t['platform']}"]
    elif cmd == "self-test":
        out = [tool_line(doc)] + [f"  {'ok  ' if c['ok'] else 'FAIL'} {c['name']}" + (f": {c['detail']}" if c.get("detail") else "") for c in doc["checks"]]
        out += [f"sample-hash: {doc['sample_sha256']}", f"self-test: {'ok' if doc['ok'] else 'FAILED'} (python {doc['tool']['python']} on {doc['tool']['platform']})"]
    elif cmd == "types":
        from . import typed
        out = typed.human(doc)
    elif cmd == "go":
        out = ["# plain `go build`, `go test` and `go run` now check Rattle types in this shell; put the line in the project's own set-up to keep it",
               f"export GOFLAGS='{doc['goflags']}'"]
    elif cmd == "check":
        out = header_lines(doc)
        for file in doc["files"]:
            shown = [line for f in file.get("functions", ()) for line in function_lines(f)]
            head = f"{file['path']}: {file['status']}"
            if file["status"] == "ok":
                head = f"{file['path']}: {len(file['functions'])} function(s)" + (f", {file['eol']}" if file.get("eol") not in (None, "lf") else "")
                if file.get("diff"):
                    d = file["diff"]
                    head += f"; changed by hash: {d['reported']} of {d['functions']}" + (f"; removed: {', '.join(d['removed'])}" if d.get("removed") else "")
            elif file.get("detail"):
                head += f": {file['detail']}"
            out += [head] + shown
            out += [f"    {x}" for x in file.get("notes", ())]
            if file.get("refused"):
                out.append(f"    not read, outside what the checker knows of {file['language']}: {len(file['refused'])} function(s)")
                out += [f"      {name}: {why}" for name, why in sorted(file["refused"].items())]
        s = doc["summary"]
        out.append(f"summary: {s['files']} file(s), {s['functions']} function(s), {s['sites']} site(s): "
                   + (", ".join(f"{n} {k}" for k, n in s["by_status"].items()) or "none")
                   + (f"; {s['guessed']} under GUESSED assumptions" if s.get("guessed") else ""))
        e = doc["exit"]
        if e.get("fail_on"):
            out.append(f"--fail-on {','.join(e['fail_on'])}: " + ("holds: " + ", ".join(f"{n} {k}" for k, n in e["reasons"].items() if n) if e["code"] else "does not hold"))
    elif cmd == "explain":
        out = header_lines(doc)
        f = doc["function"]
        out += [f"{doc['file']['path']}::{f['name']}"] + function_lines(f, every=True)
        for s in f.get("sites") or ():
            out.append(f"  site {s['n']} ({s['kind']}, line {s['line']}): {s.get('words', '')}")
            for a in (s.get("local") or {}).get("assumptions", ()):
                out.append(f"      rests on [{a['grade']}] {a['class']}: {a['text']}")
        if f.get("note"):
            out.append(f"  {f['note']}")
    elif cmd == "lookup":
        out = header_lines(doc) + [f"hash {doc['hash']}  {index_words(doc['index'])}"]
        out += [f"  index row: {r['says']} (context {r['context'][:12]})" for r in doc["index"].get("validations", ())]
        out += [f"  record: {r['name']}  {r['pointer']}" for r in doc.get("records", ())]
        if doc["index"].get("detail"):
            out.append(f"  {doc['index']['detail']}")
    elif cmd == "similar":
        f = doc["function"]
        out = header_lines(doc) + [f"{doc['file']['path']}::{f['name']}  hash {f['hash'][:16]}  index: {doc['index']['status']}"]
        out += [f"  {s['marker']}: {s['name']}  {s['path']}:{s['line']}-{s['end_line']}  score {s['score']:.2f}  {s['relation']}" for s in doc["index"].get("similar", ())]
        if doc["index"].get("detail"):
            out.append(f"  {doc['index']['detail']}")
    elif cmd in ("deps", "impact", "merge-check", "claim", "release", "claims", "guard", "hook"):
        from . import multi
        out = [tool_line(doc)] + multi.human(doc)
    return "\n".join(out) + "\n"
