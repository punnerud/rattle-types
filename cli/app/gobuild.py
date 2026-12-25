"""`go build` with Rattle types: a value that is not shown to meet its type's condition stops the build.

`rtcheck go setup` compiles goport/gosrc (dump.go, types.go) to one program, `rattle-go`, and writes what it needs beside
it. Go runs that program in front of its own tools (`go build -toolexec=PATH`). It runs the compiler first; for a package that
has or uses a type with a condition it then hands the package, as the compiler saw it, to `judge` here. Nothing in the
compiled program changes: this is a check and no translation.

What stops a build:
  - a value of such a type that is made and not shown to meet the condition, in any function;
  - in a function that HAS a Rattle type (in its signature or by name in its body) or is marked //rattle:safe, and in whatever
    it calls: anything that is not shown to end in no panic (index, slice, division, shift, nil, a store into a nil map,
    `panic` itself), anything that the checker does not read, and a call that leaves what is covered;
  - a //rattle: comment that nobody understands.
Not covered: running out of memory or stack, a loop without end, a data race, and whether the result is the one that was meant.
"""
import contextlib
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from shared import refine
from shared import tree as T

from . import info, native, source
from .source import UsageError


def zipapp():
    """The file that is running now."""
    here = os.path.abspath(sys.argv[0])
    if not os.path.isfile(here):
        raise UsageError("`go` needs the built tool: run the rtcheck file itself")
    return here


def install(a):
    """rattle-go and its settings: (path, goroot). One folder for each build of this tool and each way to call it."""
    try:
        godump = native.go_tool()
    except native.ToolMissing as e:
        raise UsageError(str(e)) from None
    source_of, me = godump.dumper(), zipapp()
    command = [sys.executable, "-I", me, "go-judge"]
    if a.antt:
        from . import anttrun
        if not os.path.isfile(a.antt):
            raise UsageError(f"--antt {a.antt}: no such file")
        command += ["--antt", os.path.abspath(a.antt), "--rattle", anttrun.find_rattle(a.antt, a.rattle)]
    config = {"Command": command, "ID": native.hashlib.sha256(json.dumps([info.build_info()["tool_hash"], command[4:]]).encode()).hexdigest()[:20],
              "Goroot": str(godump.GOROOT)}
    folder = native.home() / "go-build" / native.hashlib.sha256(json.dumps(config).encode()).hexdigest()[:12]
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / ("rattle-go" + Path(source_of).suffix)
    for p, data in ((folder / "rattle-go.json", json.dumps(config).encode()), (exe, Path(source_of).read_bytes())):
        if not p.exists() or p.read_bytes() != data:
            tmp = p.with_name(f"{p.name}.{os.getpid()}")
            tmp.write_bytes(data)
            tmp.chmod(0o755)
            os.replace(tmp, p)
    return exe, godump.GO


def cmd_go(a):
    if not a.args:
        raise UsageError("go needs `setup`, or a command of Go: rtcheck go build ./...")
    exe, go = install(a)
    if a.args == ["setup"]:
        from .main import base_doc
        return {**base_doc("go"), "path": str(exe), "goflags": f"-toolexec={exe}", "judged_by": "AnTT" if a.antt else None}, info.EXIT_OK
    if a.args[0] not in ("build", "test", "run", "install", "vet", "list"):
        raise UsageError(f"go {a.args[0]}: only build, test, run, install, vet and list run the compiler; use `go` itself for the rest")
    sys.stdout.flush()
    raise SystemExit(subprocess.run([str(go), a.args[0], f"-toolexec={exe}", *a.args[1:]]).returncode)


def words(site, name, conds):
    need = f"{name} needs {refine.shown(conds)}"
    r = site["local"]
    if site["status"] == "unknown" and "by its constants" in (r.get("reason") or ""):
        return f"this value breaks its type: {need}"
    if site["moved_to_caller"]:
        when = "; ".join(r.get("preconditions", ()))
        return f"not shown to be a {name}: {need}" + (f". It is one only if {when}" if when and len(when) <= 80 else "") + ". Test the value first"
    return f"not shown to be a {name}: {need}. Test the value first"


RISK = {"division": "the divisor may be 0", "index": "the index may be out of range", "shift": "the shift count may be negative", "nil": "the pointer may be nil",
        "panic": "this panic may be reached"}

# Functions of Go's standard library that end in no panic, whatever they are given. This list is trusted: it was made by reading
# their documentation and source. A function that panics for some argument (strings.Repeat, strconv.FormatInt, bits.Div) is not in it.
STD = {f"{p}.{n}" for p, names in {
    "strings": "Compare Contains ContainsAny ContainsRune Count Cut CutPrefix CutSuffix EqualFold Fields HasPrefix HasSuffix Index IndexAny IndexByte IndexRune LastIndex "
               "LastIndexByte Replace ReplaceAll Split SplitAfter SplitN ToLower ToUpper Trim TrimLeft TrimPrefix TrimRight TrimSpace TrimSuffix",
    "strconv": "Atoi Itoa ParseBool ParseInt ParseUint Quote Unquote",
    "errors": "New",
    "math/bits": "LeadingZeros LeadingZeros32 LeadingZeros64 Len Len8 Len16 Len32 Len64 OnesCount OnesCount8 OnesCount16 OnesCount32 OnesCount64 Reverse Reverse32 Reverse64 "
                 "ReverseBytes ReverseBytes32 ReverseBytes64 RotateLeft RotateLeft8 RotateLeft16 RotateLeft32 RotateLeft64 TrailingZeros TrailingZeros32 TrailingZeros64",
    "unicode": "IsControl IsDigit IsLetter IsLower IsNumber IsPrint IsPunct IsSpace IsSymbol IsUpper ToLower ToUpper",
    "unicode/utf8": "RuneCount RuneCountInString RuneLen Valid ValidRune ValidString",
    "bytes": "Compare Contains Count Equal HasPrefix HasSuffix Index IndexByte TrimSpace",
    "sort": "Ints Strings SearchInts SearchStrings"}.items() for n in names.split()}


def shown(site):
    """Is this obligation met with nothing left for the callers?"""
    return site["status"] in ("planned", "proved (local)", "no obligation") and not site["moved_to_caller"]


def when(site):
    text = "; ".join(site["local"].get("preconditions", ()))
    return f" (it is not if {text})" if text and len(text) <= 80 else ""


def unit(dump, fn):
    """The name that a call of this function has in a tree (golower.callee)."""
    sig, owner = fn.get("sig") or {}, ""
    if "recv" in sig:
        t = dump["types"][sig["recv"]]
        t = dump["types"][t["e"]] if t["k"] == "ptr" else t
        owner = t.get("n", "?").rsplit(".", 1)[-1] + "."
    count = f"@{fn['line']}" if fn["name"] in ("init", "_") else ""
    return f"{dump['path']}.{owner}{fn['name']}{count}"


def nodes(x):
    """Every record of a dumped syntax tree."""
    todo = [x]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            yield x
            todo += x.values()
        elif isinstance(x, list):
            todo += x


def called(dump, fn):
    """{the name of a function that this one names: what its package promises, or None for the same package}."""
    out = {}
    for x in nodes(fn["decl"]):
        o = x.get("o") if x.get("k") == "Ident" else None
        if o and o.get("k") == "func" and not o.get("def"):
            full = o["full"]
            if full.startswith("("):
                owner, method = full[1:].split(").", 1)
                full = f"{owner.lstrip('*')}.{method}"
                if o["same"]:
                    full = f"{dump['path']}.{owner.lstrip('*').rsplit('.', 1)[-1]}.{method}"
            elif o["same"]:
                full = f"{dump['path']}.{x['Name']}"
            out[full] = None if o["same"] else o.get("promise", "")
    return out


def covered(dump, rows):
    """{unit: why all of it has to be covered}: every function that has a Rattle type, and whatever it calls in its package."""
    out = {name: fn["cover"] for name, (fn, _, _) in rows.items() if fn["cover"] and not fn["trust"]}
    todo = list(out)
    while todo:
        name = todo.pop()
        for c in called(dump, rows[name][0]):
            if c in rows and c not in out and not rows[c][0]["trust"]:
                out[c] = f"is called by {name.removeprefix(dump['path'] + '.')}, which has to be covered"
                todo.append(c)
    return out


def calls(dump, short, fn, tree, rows):
    """The calls of a covered function that leave what is covered."""
    said, out = called(dump, fn), []
    for x in T.walk(tree.body):
        if isinstance(x, T.Call) and x.fn not in rows and not (said.get(x.fn) in ("covered", "trusted") or said.get(x.fn) == "std" and x.fn in STD):
            why = "it may panic for some arguments, or nobody has looked" if said.get(x.fn) == "std" else "it has no Rattle type and no //rattle:safe"
            out.append((fn["path"], *x.at[:2], f"{short} calls {x.fn}, which is not covered: {why}. Put the call in a function of its own with //rattle:trust REASON, if you know that it is fine"))
    return out


def guarded(x):
    """The tree with the obligation that no `panic` is reached before each one."""
    if isinstance(x, tuple):
        out = []
        for y in x:
            if isinstance(y, T.Raise):
                out.append(T.Do(refine.Never(at=y.at), at=y.at))
            out.append(guarded(y))
        return tuple(out)
    if isinstance(x, T.Loose):
        new = {f.name: guarded(getattr(x, f.name)) for f in dataclasses.fields(x) if isinstance(getattr(x, f.name), (tuple, T.Loose))}
        return dataclasses.replace(x, **{k: v for k, v in new.items() if v is not getattr(x, k)}) if new else x
    return x


def loose_ends(fn, made):
    """What the lowering has no obligation for is said as it is: a gap in it must not be a gap in the check."""
    return [(f, l, c, what) for f, l, c, what in fn["makes"] if ("is made here" in what or " breaks " in what) and (l, c) not in made and fn["read"]
            or "a slice that may" in what or what.startswith(("clear", "generic", "a pointer"))]


def problems(dump, antt=None):
    """[(file, line, column, message)] of one package that Go's compiler accepted."""
    from goport import golower, rules
    out = []
    for text in dump["stray"]:
        place, _, comment = text.partition(": ")
        file, line, col = place.rsplit(":", 2)
        out.append((file, int(line), int(col), f"`{comment}` is not understood: //rattle:type CONDITION stands above a type, //rattle:trust REASON above a function"))
    for t in dump["types"]:
        if t and t.get("mustnot"):
            out.append(("", 0, 0, f"the condition of {t['n']} is not understood: {t['mustnot']}"))
        elif t and t.get("must") and (dump["types"][t["u"]] or {}).get("n") not in golower.INT_NAMES and (dump["types"][t["u"]] or {}).get("n") not in ("int", "uint", "uintptr"):
            out.append(("", 0, 0, f"{t['n']} has a condition and is no integer type"))
    near = "/".join(dump["path"].split("/")[:2])
    for p in dump["blind"]:
        if p.startswith(near + "/") or p.startswith(near + "@"):
            out.append(("", 0, 0, f"{p} cannot be read, so the conditions of its types are not known: build without -trimpath"))
    out += [(f, l, c, what) for f, l, c, what in dump["vars"]]
    language = rules.language(dump["header"])
    rows = {unit(dump, fn): ({**fn, "read": tree is not None}, tree, why) for _, fn, tree, why in golower.functions(dump, crashes=True)}
    asked = covered(dump, rows)
    for name, (fn, tree, why) in rows.items():
        if fn["trust"] or not fn["body"] and name not in asked:
            continue
        short, here = name.removeprefix(dump["path"] + "."), (fn["path"], fn["line"], 1)
        made = {x.at[:2]: (x.name, x.conds) for x in T.walk(tree.body) if isinstance(x, refine.Meets)} if tree is not None else {}
        if name in asked:
            out += [(f, l, c, what) for f, l, c, what in fn["stores"]]
            if tree is not None:
                tree = guarded(tree)
                out += calls(dump, short, fn, tree, rows)
        elif not made:
            out += loose_ends(fn, made)
            if tree is None:
                out += [(f, l, c, f"{what}, in a function that the checker does not read ({'; '.join(sorted(why))})") for f, l, c, what in fn["makes"]]
            continue
        if tree is None:
            out += [(f, l, c, what) for f, l, c, what in fn["makes"]]
            out.append((*here, f"{short} {asked[name]}, so all of it has to be covered, and the checker does not read: {'; '.join(sorted(why))}"))
            continue
        out += loose_ends(fn, made)
        got = native.GO.findings(Text(language), {"qualname": name, "line": fn["line"], "tree": tree}, antt)
        if got["too_large"]:
            out.append((*here, f"{short} is too large to check"))
            continue
        for s in got["sites"]:
            place = (fn["path"], s["line"], s["col"] + 1)
            if shown(s):
                continue
            if s["kind"] == "type":
                out.append((*place, words(s, *made[s["line"], s["col"] + 1])))
            elif name in asked:
                out.append((*place, f"{RISK.get(s['kind'], s['kind'])}{when(s)}. {short} {asked[name]}, so all of it has to be covered"))
        if name in asked:                                     # an operation that the checker never came to is not one that it covered
            seen = {({"division": "divisor"}.get(s["kind"], s["kind"]), s["line"], s["col"]) for s in got["sites"]}
            for x in T.walk(tree.body):
                kind = "divisor" if isinstance(x, T.Op) and x.op in T.DIVISIONS else "shift" if isinstance(x, T.Op) and x.op in T.SHIFTS else "nil" if isinstance(x, T.NonNil) else None
                if kind and (kind, x.at[0], max(x.at[1] - 1, 0)) not in seen:
                    out.append((fn["path"], x.at[0], x.at[1], f"{RISK[{'divisor': 'division'}.get(kind, kind)]}: the checker did not come to this place"))
    return sorted(set(out))


def shown_sites(dump, lines, antt=None):
    """{line of the function: [(kind, line, is it shown with no condition left to the callers)]} of these functions of a package."""
    from goport import golower, rules
    out, module = {}, Text(rules.language(dump["header"]))
    for name, fn, tree, why in golower.functions({**dump, "funcs": [f for f in dump["funcs"] if (f["path"], f["line"]) in lines]}, crashes=True):
        if tree is not None:
            got = native.GO.findings(module, {"qualname": name, "line": fn["line"], "tree": tree}, antt)
            out[fn["path"], fn["line"]] = [(s["kind"], s["line"], s["status"] in ("planned", "proved (local)", "no obligation") and not s["moved_to_caller"]) for s in got["sites"]]
    return out


class Text:
    """What Adapter.findings asks of a module."""

    def __init__(self, language):
        self.language = language

    def text(self):
        return "utf-8", []


@contextlib.contextmanager
def kernel(a):
    """AnTT, if --antt names one, else None."""
    if not a.antt:
        yield None
        return
    from . import anttrun
    antt = anttrun.Local(a.antt, anttrun.find_rattle(a.antt, a.rattle), tempfile.mkdtemp(prefix=info.NAME + "-antt-"))
    try:
        antt.warm()
        yield antt
    finally:
        antt.close()


def cmd_judge(a):
    dump = json.loads(sys.stdin.buffer.read())
    with kernel(a) as antt:
        found = problems(dump, antt)
    for file, line, col, what in found:
        sys.stderr.write((f"{file}:{line}:{col}: " if file else "") + what + "\n")
    sys.stderr.flush()
    raise SystemExit(1 if found else 0)
