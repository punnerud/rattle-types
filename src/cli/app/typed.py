"""`rtcheck types PATH...`: Rattle types, for languages whose own build has no place for a check (Go has: gobuild.py).

A language module has `problems(files, antt, root)`: files is [(path as the person gave it, its bytes)], ALL files of the language
below the paths; it returns ([(file, line, column, what)], {"covered": n, "functions": n, "trusted": [(file, line, name, reason)]}).
The rule itself is shared/cover.py. Exit 1 if there is anything to say, so the command can stand in CI, in a git hook, or in
front of the ordinary build.
"""
import os

from . import info, jtypes, ktypes, pytypes, source
from .gobuild import kernel
from .source import UsageError

LANGUAGES = {"python": ((".py", ".pyw"), pytypes), "kotlin": ((".kt",), ktypes), "java": ((".java",), jtypes)}


def cmd_types(a):
    from .main import base_doc
    if not a.paths:
        raise UsageError("types needs files or folders")
    paths = []
    for p in a.paths:
        if os.path.isdir(p):
            paths += source.walk(p, tuple(e for ext, _ in LANGUAGES.values() for e in ext))
        elif os.path.isfile(p):
            paths.append(p)
        else:
            raise UsageError(f"{p}: no such file or folder")
    doc = {**base_doc("types"), "languages": {}, "problems": [], "warnings": [], "judged_by": "AnTT" if a.antt else None}
    with kernel(a) as antt:
        for name, (ext, module) in LANGUAGES.items():
            files = []
            for p in dict.fromkeys(paths):
                if p.lower().endswith(ext):
                    with open(p, "rb") as f:
                        files.append((p, f.read()))
            if files:
                found, facts = module.problems(files, antt)
                doc["warnings"] += [dict(file=f, line=l, column=c, what=w) for f, l, c, w in facts.pop("warnings", ())]
                doc["languages"][name] = {"files": len(files), **facts}
                doc["problems"] += [dict(file=f, line=l, column=c, what=w) for f, l, c, w in found]
    if not doc["languages"]:
        raise UsageError("no file there of a language that `types` reads: " + ", ".join(LANGUAGES) + ". For Go it is `rtcheck go build`")
    for found in (doc["problems"], doc["warnings"]):
        found.sort(key=lambda x: (x["file"], x["line"], x["column"], x["what"]))
    return doc, info.EXIT_FAIL_ON if doc["problems"] else info.EXIT_OK


def human(doc):
    out = [f"{p['file']}:{p['line']}:{p['column']}: {p['what']}" for p in doc["problems"]]
    out += [f"{p['file']}:{p['line']}:{p['column']}: warning: {p['what']}" for p in doc["warnings"]]
    for name, x in doc["languages"].items():
        out += [f"trusted, not checked: {f}:{l}: {n} ({why})" for f, l, n, why in x["trusted"]]
        out.append(f"{name}: {x['covered']} of {x['functions']} functions have to be covered" + (f", {len(x['trusted'])} trusted" if x["trusted"] else "") + (f", {x['weak']} weakly covered" if x.get("weak") else "")
                   + (f"; judged by {doc['judged_by']}" if doc["judged_by"] else ""))
    n = len(doc["problems"])
    return out + [(f"{n} problem(s)" if n else "ok") + (f", {len(doc['warnings'])} warning(s): nobody has checked those places" if doc["warnings"] else "")]
