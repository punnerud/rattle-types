"""The tool's tests:  python3 -I cli/tests.py [--update-golden] [--source worktree|REV] [--keep] [--only WORD]

Every check runs the built zipapp as its own process, as a user would. Every planted fault runs the same check
against the same sources with one thing broken on purpose (through a small driver that patches a function before
it calls the tool), and the check must then fail: a fault that no check notices is itself a failure.

What is checked:

  build        two builds of the same inputs are the same bytes; the archive holds nothing of this machine
  schema       the JSON of every command equals the golden files of cli/golden (the tool block, timings and the
               index's place are blanked first); so does the short human form of one run
  diff         --diff and --staged report exactly the functions whose tree changed: one changed only through a
               module constant that it names is reported, one whose text moved or lost a comment is not
  bytes        CR LF and byte-order-mark copies give the same hashes; a CR LF file that git stores with LF gives
               the same anchors too
  index        a validation only for an exact hash (a renamed local, a changed constant: none); a guessed grade
               is flagged everywhere; a folder and an http server answer alike; an unreachable or broken index
               is never "not found"; the cache is used, and not with --no-cache
  statuses     nothing is `proved` without a kernel; exit statuses 0, 1, 2 and 3
  platforms    the self-test passes and prints the pinned sample hash; so do other Python versions found here
  agents       the commands for several agents on one code base: cli/tests_multi.py lists what is checked

The sources are the working tree's. If the working tree does not give the pinned hashes (somebody's change to
shared/ is in flight), that is reported as a failure, and the other checks then run on the last commit's
shared/, pyport/ and index/ so that they still say something.

Everything is written below scratch/cli/. Nothing leaves the machine: the http server is on 127.0.0.1.
"""
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import build as B                                              # noqa: E402
import tests_multi as TM                                       # noqa: E402
from app import info                                           # noqa: E402

GOLDEN = os.path.join(HERE, "golden")
WORK = os.path.join(REPO, "scratch", "cli", f"tests-{os.getpid()}")
UPDATE = "--update-golden" in sys.argv
RESULTS = []                                                   # (name, ok, detail)

DRIVER = """
import sys
stage, fault, argv = sys.argv[1], sys.argv[2], sys.argv[3:]
sys.path.insert(0, stage)
sys.dont_write_bytecode = True
from app import main, indexio, pyadapter, report, source, info
from index import validate as V
FAULTS = {}
def fault_of(f):
    FAULTS[f.__name__] = f
    return f

@fault_of
def none():
    pass

@fault_of
def climbs():                            # the search for the project's folder leaves the project's own git repository
    import os, types
    from app import multi
    names = lambda m: {k: getattr(m, k) for k in dir(m) if not k.startswith("__")}
    path = types.SimpleNamespace(**{**names(os.path), "exists": lambda p: os.path.basename(p) != ".git" and os.path.exists(p)})
    multi.os = types.SimpleNamespace(**{**names(os), "path": path})

@fault_of
def diff_by_text():                      # "unchanged" taken from the text diff, not from the hash
    main.changed = lambda d, old: d["anchor"] not in old["anchors"]

@fault_of
def crlf_kept():                         # CR LF never normalised
    real = source.blob_form
    source.blob_form = lambda raw, path=None, git=None, normalise=True: real(raw, path, git, False)

@fault_of
def shape_fallback():                    # a lookup that falls back to "the same code with other names"
    real = main.index_block
    def bad(ix, f, lookup=None):
        blk = real(ix, f)
        if ix is not None and blk.get("status") == "not found":
            for i in ix.store.shape(bytes.fromhex(f["shape"])):
                rows = ix.store.validations(ix.store.function(i)["hash"])
                if rows:
                    blk = indexio.block(rows)
                    indexio.merge(f["sites"], f["line"], blk)
        return blk
    main.index_block = bad

@fault_of
def guessed_unflagged():                 # a row's guessed grade is not flagged
    real = indexio.row
    indexio.row = lambda v: {**real(v), "guessed": False}

@fault_of
def guessed_as_declared():               # a guessed grade shown as a declared one, consistently, with the guard off
    real = indexio.row
    def bad(v):
        r = real(v)
        for o in r["obligations"]:
            if o.get("grade") == "guessed":
                o["grade"] = "declared"
        return {**r, "grade": "declared" if r["grade"] == "guessed" else r["grade"], "guessed": False}
    indexio.row = bad

@fault_of
def failure_is_not_found():              # a failed read of the index answers "not found"
    def bad(self, fn):
        try:
            return fn(), None
        except Exception:
            return [], None
    indexio.Index._ask = bad
    real = indexio.Index.__init__
    def init(self, where, *a, **k):
        real(self, where, *a, **k)
        if self.state != "ok":
            self.state, self.store = "ok", type("Empty", (), {"validations": lambda s, h: [], "exact": lambda s, h: [], "shape": lambda s, h: []})()
    indexio.Index.__init__ = init

@fault_of
def planned_is_proved():                 # the helper's plan called proved, with no kernel
    pyadapter.LOCAL["proved"] = pyadapter.LOCAL["moved"] = "proved (local)"
    report.guard = lambda doc: doc

@fault_of
def schema_changed():                    # a field of the schema renamed
    real = pyadapter.identity
    pyadapter.identity = lambda d: {("anchor_sha256" if k == "anchor" else k): v for k, v in real(d).items()}

@fault_of
def other_hashing():                     # the hashing changed: every hash moves
    from shared import hashing
    hashing.FORMAT = "trees-2"

@fault_of
def crash():                             # the tool itself fails
    def bad(a):
        raise RuntimeError("planted")
    main.cmd_check = bad

@fault_of
def always_cached():                     # --no-cache ignored
    real = main.open_index
    def bad(a):
        a.no_cache = False
        return real(a)
    main.open_index = bad

FAULTS[fault]()
sys.exit(main.main(argv))
"""
DRIVER = DRIVER.replace("\nFAULTS[fault]()\n", TM.FAULTS + "\nFAULTS[fault]()\n")       # the faults of the multi-agent commands


# ---------------------------------------------------------------- running the tool

class Tool:
    """The tool as one way to run it: the zipapp, or the driver over the staged sources with one fault."""

    def __init__(self, pyz=None, stage=None, fault=None, python=None):
        self.pyz, self.stage, self.fault, self.python = pyz, stage, fault, python or sys.executable

    def raw(self, argv, cwd=None, env=None):
        cmd = [self.python, "-I", self.pyz] if self.fault is None else [self.python, "-I", "-c", DRIVER, self.stage, self.fault]
        full = {**os.environ, **(env or {})}
        if not (env and info.ENV_INDEX in env):
            full.pop(info.ENV_INDEX, None)
        p = subprocess.run(cmd + list(argv), cwd=cwd, env=full, capture_output=True, timeout=300)      # one that runs away is a failure, not a full disk
        return p.returncode, p.stdout, p.stderr

    def json(self, argv, cwd=None, env=None):
        code, out, err = self.raw([*argv, "--json"], cwd, env)
        try:
            return code, json.loads(out.decode("utf-8"))
        except ValueError:
            return code, {"NOT JSON": out.decode("utf-8", "replace")[:300], "stderr": err.decode("utf-8", "replace")[-600:]}


def blank(doc):
    """A document without what differs between builds, machines and runs."""
    doc = json.loads(json.dumps(doc))
    if isinstance(doc.get("tool"), dict):
        doc["tool"] = {k: (v if k in ("name", "version", "built") else "<blanked>") for k, v in doc["tool"].items()}
    head = doc.get("header") or {}
    if isinstance(head.get("index"), dict):
        for k in ("where", "requests", "from_cache"):
            if k in head["index"]:
                head["index"][k] = "<blanked>"
        head["index"].pop("rules_match", None)
        head["index"].pop("rules_note", None)
    if isinstance(doc.get("summary"), dict):
        doc["summary"]["seconds"] = "<blanked>"
    for k in ("sample_sha256", "expected_sha256"):
        if k in doc:
            doc[k] = "<blanked>"
    return doc


def golden(name, got):
    """Problems of a document against its golden file. With --update-golden the file is written."""
    path = os.path.join(GOLDEN, name)
    text = got if isinstance(got, str) else json.dumps(blank(got), indent=1, ensure_ascii=False) + "\n"
    if UPDATE:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            want = f.read().replace("\r\n", "\n")
    except FileNotFoundError:
        return [f"no golden file {name} (run with --update-golden and review it)"]
    if want == text:
        return []
    a, b = want.split("\n"), text.split("\n")
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return [f"{name} differs at line {i + 1}: golden {a[i:i + 1]!r}, now {b[i:i + 1]!r}"]


def functions(doc):
    return {(file["path"], f["name"]): f for file in doc.get("files", ()) for f in file.get("functions", ())}


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def git(cwd, *args):
    p = subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
                       cwd=cwd, capture_output=True)
    assert p.returncode == 0, (args, p.stderr.decode("utf-8", "replace"))
    return p.stdout


# ---------------------------------------------------------------- fixtures

SAMPLE = info._disk(HERE)("sample/sample.py")                  # LF, whatever the checkout has

MOD_1 = '''N = 4
LIMIT = 10


def scale(x: int) -> int:
    return x // N


def keep(xs: list):
    return xs[0]


def moved(a: int, b: int) -> int:
    return a % b


def edited(a: int) -> int:
    # a comment
    return a // 2


def gone(a: int) -> int:
    return a >> 1


def bounded(a: int) -> int:
    return a % 7 + LIMIT
'''


def mod_2():
    s = MOD_1.replace("N = 4", "N = 0").replace("    # a comment\n", "    # another comment, and a docstring would do the same\n")
    s = s.replace("def moved(a: int, b: int) -> int:\n    return a % b\n\n\n", "")
    s = s.replace("def gone(a: int) -> int:\n    return a >> 1\n\n\n", "")
    return s + "\n\ndef moved(a: int, b: int) -> int:\n    return a % b\n\n\ndef added(k: int) -> int:\n    return 1 << k\n"


def make_fixtures(stage):
    """The folders that the checks run in. Returns their paths."""
    fx = {"plain": os.path.join(WORK, "fx", "plain"), "repo": os.path.join(WORK, "fx", "repo"), "eol": os.path.join(WORK, "fx", "eol"),
          "index": os.path.join(WORK, "fx", "index"), "cache": os.path.join(WORK, "fx", "cache")}
    edited = SAMPLE.replace(b"return n // 2", b"return n // 3")                        # half: a changed constant
    edited = edited.replace(b"    s = 0\n", b"    acc = 0\n").replace(b"        s += xs[i]\n    return s\n", b"        acc += xs[i]\n    return acc\n")
    assert edited.count(b"acc") == 3 and b"n // 3" in edited
    write(os.path.join(fx["plain"], "sample.py"), SAMPLE)
    write(os.path.join(fx["plain"], "edited.py"), edited)
    write(os.path.join(fx["plain"], "words.py"), "def del_på(å, b):\n    return å / b  # «π»\n")
    write(os.path.join(fx["plain"], "Other.h"), "class Other {}\n")
    fx["bad"] = os.path.join(WORK, "fx", "bad")
    write(os.path.join(fx["bad"], "broken.py"), "def f(:\n")
    write(os.path.join(fx["bad"], "Other.h"), "class Other {}\n")
    # a repository with two versions of one module
    repo = fx["repo"]
    write(os.path.join(repo, "pkg", "m.py"), MOD_1)
    write(os.path.join(repo, "old_name.py"), "def stays(a: int, b: int) -> int:\n    return a // b\n")
    write(os.path.join(repo, "dead.py"), "def last(xs: list):\n    return xs[-1]\n")
    write(os.path.join(repo, "A.h"), "class A {}\n")
    write(os.path.join(repo, "notes.txt"), "one\n")
    git(repo, "init", "-q", ".")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    write(os.path.join(repo, "pkg", "m.py"), mod_2())
    git(repo, "mv", "old_name.py", "new_name.py")
    git(repo, "rm", "-q", "dead.py")
    write(os.path.join(repo, "fresh.py"), "def fresh(a, b):\n    return a / b\n")
    write(os.path.join(repo, "A.h"), "class A { }\n")
    write(os.path.join(repo, "notes.txt"), "two\n")
    # line ends: a repository that stores LF and has CR LF in the working tree, and a folder that git does not convert
    eol = fx["eol"]
    write(os.path.join(eol, "lf", "sample.py"), SAMPLE)
    for name, data in (("crlf.py", SAMPLE.replace(b"\n", b"\r\n")), ("bom.py", b"\xef\xbb\xbf" + SAMPLE), ("lf.py", SAMPLE),
                       ("latin.py", b"# -*- coding: latin-1 -*-\n" + SAMPLE.decode("utf-8").encode("latin-1"))):
        write(os.path.join(eol, "auto", name), data)
        write(os.path.join(eol, "asis", name), data)
    for d, auto in (("auto", "true"), ("asis", "false")):
        git(os.path.join(eol, d), "init", "-q", ".")
        git(os.path.join(eol, d), "config", "core.autocrlf", auto)
        git(os.path.join(eol, d), "config", "core.safecrlf", "false")
    # a small index over the sample, with rows that are marked as written by this test
    sys.path.insert(0, stage)
    from index import build as IB
    from index import validate as V
    src = os.path.join(WORK, "fx", "indexed")
    write(os.path.join(src, "sample.py"), SAMPLE)
    files = IB.scan(src, "3.12")
    by = {f["qualname"]: f for e in files for f in e["fns"]}
    what = {"TEST": "rows written by cli/tests.py: they validate nothing", "language": "python", "language version": "any"}
    ctx = V.context_hash(what)

    def row(name, *obs):
        o = [V.obligation(k, {"kind": kind, "result": result, "assumes": [[c, "a text of the test"] for c in classes], "proof": None}, line)
             for k, (kind, result, classes, line) in enumerate(obs)]
        return {"hash": by[name]["hash"], "context": ctx, "checker": "TEST-ONLY", "checker_version": "0", "result": V.verdict(o),
                "proof_hash": None, "proof_at": None, "note": "TEST ROW of cli/tests.py, not a validation", "detail": V.detail(o)}
    rows = [row("half", ("divisor", "proved", ["declared"], 1)), row("mean", ("divisor", "proved", ["guess"], 1)),
            row("ratio", ("divisor", "moved", ["declared"], 1)), row("total", ("index", "proved", ["guess", "fixed"], 3)),
            row("Ring.at", ("index", "unknown", [], 1), ("divisor", "unknown", [], 1)),
            row("first", ("index", "proved", [], 7))]                       # another line: its site cannot be matched
    IB.build(files, fx["index"], valids=rows, contexts={ctx: what}, formats=("static",),
             sources=[{"repo": None, "ref": None, "commit": None, "prefix": "", "derived": "a test corpus"}])
    fx["hash"] = {k: v["hash"].hex() for k, v in by.items()}
    return fx


class Server:
    """The index's folder on http://127.0.0.1, in this process."""

    def __init__(self, root):
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=root))
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


# ---------------------------------------------------------------- the checks: each returns its problems

def check_schema(t, fx):
    out = []
    plain = fx["plain"]
    code, doc = t.json(["version"])
    out += golden("version.json", doc) + ([f"version: exit {code}"] if code else [])
    if not (doc.get("schema") == info.SCHEMA and len(str((doc.get("tool") or {}).get("tool_hash"))) == 32 and len(str((doc.get("tool") or {}).get("rules_hash"))) == 32):
        out.append("version: no schema number, tool hash or rules hash")
    for name, argv in (("check-sample.json", ["check", "sample.py"]),
                       ("check-index.json", ["check", "sample.py", "edited.py", "words.py", "Other.h", "--index", fx["index"]]),
                       ("check-brief.json", ["check", ".", "--brief", "--similar", "0", "--index", fx["index"]]),
                       ("explain.json", ["explain", "sample.py::ratio", "--index", fx["index"]]),
                       ("explain-unknown.json", ["explain", "sample.py::Ring.at"]),
                       ("lookup.json", ["lookup", fx["hash"]["mean"], "--index", fx["index"]]),
                       ("lookup-prefix.json", ["lookup", fx["hash"]["half"][:16], "--index", fx["index"]]),
                       ("lookup-none.json", ["lookup", "0" * 64, "--index", fx["index"]]),
                       ("similar.json", ["similar", "edited.py::half", "--index", fx["index"]]),
                       ("no-index.json", ["lookup", fx["hash"]["mean"]]),
                       ("self-test.json", ["self-test"])):
        code, doc = t.json(argv, cwd=plain)
        out += golden(name, doc) + ([f"{name}: exit {code}"] if code else [])
        if doc.get("schema") != info.SCHEMA:
            out.append(f"{name}: no schema number")
    code, doc = t.json(["explain", "sample.py::nope"], cwd=plain)
    out += golden("error-usage.json", doc) + ([f"usage error: exit {code}, not 2"] if code != 2 else [])
    code, doc = t.json(["check", "--diff", "HEAD"], cwd=fx["repo"])
    out += golden("check-diff.json", doc)
    code, text, _ = t.raw(["check", "sample.py", "edited.py", "--index", fx["index"]], cwd=plain)
    lines = text.decode("utf-8").split("\n")
    out += golden("check-index.txt", "\n".join(["<tool line>"] + [ln for ln in lines[1:] if not ln.startswith("index: ")]))
    return out


def check_diff(t, fx):
    out = []
    repo = fx["repo"]
    code, doc = t.json(["check", "--diff", "HEAD"], cwd=repo)
    fns = functions(doc)
    got = {k: (f["diff"]["change"], f["diff"]["text_changed"]) for k, f in fns.items()}
    want = {("pkg/m.py", "scale"): ("changed", False),            # only the constant N that it names changed
            ("pkg/m.py", "added"): ("added", True),
            ("fresh.py", "fresh"): ("added", True)}                # an untracked file
    if got != want:
        out.append(f"--diff reports {sorted(got.items())}, expected {sorted(want.items())}")
    files = {f["path"]: f for f in doc.get("files", ())}
    if (files.get("pkg/m.py") or {}).get("diff", {}).get("removed") != ["gone"]:
        out.append(f"--diff: removed functions of pkg/m.py are {(files.get('pkg/m.py') or {}).get('diff', {}).get('removed')}, expected ['gone']")
    if (files.get("new_name.py") or {}).get("diff", {}).get("reported") != 0 or "old_name.py" not in str((files.get("new_name.py") or {}).get("note")):
        out.append("--diff: a renamed file with the same functions must be compared with its old name and report none")
    if (files.get("dead.py") or {}).get("status") != "deleted" or (files.get("dead.py") or {}).get("diff", {}).get("removed") != ["last"]:
        out.append("--diff: a deleted file must be listed with its functions as removed")
    if (files.get("A.h") or {}).get("status") != "language not supported in this build" or "notes.txt" in files:
        out.append("--diff: a changed C header must say `language not supported in this build`, and a text file must not be listed")
    if fns.get(("pkg/m.py", "scale"), {}).get("sites", [{}])[0].get("status") != "unknown":
        out.append("--diff: scale divides by N = 0 now and must not have a plan")
    code, doc = t.json(["check", "--staged"], cwd=repo)             # staged so far: the rename and the deletion only
    if functions(doc) or sorted(f["path"] for f in doc.get("files", ())) != ["dead.py", "new_name.py"]:
        out.append(f"--staged before `git add`: {sorted(functions(doc))} in {[f['path'] for f in doc.get('files', ())]}")
    code, doc = t.json(["check", "--diff", "HEAD", "pkg"], cwd=repo)
    if sorted(functions(doc)) != [("pkg/m.py", "added"), ("pkg/m.py", "scale")]:
        out.append(f"--diff HEAD pkg: {sorted(functions(doc))}")
    code, doc = t.json(["check", "--diff", "HEAD", "."], cwd=os.path.join(repo, "pkg"))
    if sorted(functions(doc)) != [("m.py", "added"), ("m.py", "scale")]:
        out.append(f"--diff from a subfolder: {sorted(functions(doc))}")
    code, doc = t.json(["check", "--diff", "HEAD", "--staged"], cwd=repo)
    if code != 2:
        out.append("--diff with --staged must be a usage error")
    code, doc = t.json(["check", "--diff", "HEAD"], cwd=fx["plain"], env={"GIT_CEILING_DIRECTORIES": os.path.dirname(fx["plain"])})
    if code != 2 or (doc.get("error") or {}).get("kind") != "usage":
        out.append(f"--diff outside a repository: exit {code}, expected 2 with a usage error object")
    return out


def check_staged(t, fx):
    """Runs after everything was staged in a copy of the repository."""
    repo = fx["repo_staged"]
    code, doc = t.json(["check", "--staged"], cwd=repo)
    got = sorted(functions(doc))
    want = [("fresh.py", "fresh"), ("pkg/m.py", "added"), ("pkg/m.py", "scale")]
    out = [] if got == want else [f"--staged reports {got}, expected {want}"]
    write(os.path.join(repo, "pkg", "m.py"), MOD_1)                 # the working tree goes back; the staged version stays
    code, doc = t.json(["check", "--staged", "pkg"], cwd=repo)
    if sorted(functions(doc)) != want[1:]:
        out.append("--staged must read the staged version, not the working tree")
    return out


def check_bytes(t, fx):
    out = []
    eol = fx["eol"]
    code, base = t.json(["check", "sample.py"], cwd=os.path.join(eol, "lf"))
    ident = lambda doc, keys: [[f[k] for k in keys] + [[(s["kind"], s["line"], s["status"], s["text"]) for s in f["sites"]]]
                               for file in doc.get("files", ()) for f in file["functions"]]
    core, full = ("name", "hash", "shape"), ("name", "hash", "shape", "anchor", "line")
    code, auto = t.json(["check", "crlf.py"], cwd=os.path.join(eol, "auto"))
    file = (auto.get("files") or [{}])[0]
    if file.get("eol") != "crlf-normalised" or ident(auto, full) != ident(base, full) or file.get("blob") != (base.get("files") or [{}])[0].get("blob"):
        out.append(f"a CR LF file that git stores with LF must give the LF copy's hashes, anchors and blob hash (eol: {file.get('eol')})")
    code, asis = t.json(["check", "crlf.py"], cwd=os.path.join(eol, "asis"))
    file = (asis.get("files") or [{}])[0]
    if file.get("eol") != "crlf-kept" or not file.get("note") or ident(asis, core) != ident(base, core):
        out.append(f"a CR LF file that git stores as it is must be kept, say so, and have the same core-tree hashes (eol: {file.get('eol')})")
    if [f["anchor"] for f in file.get("functions", ())] == [f["anchor"] for f in base["files"][0]["functions"]]:
        out.append("a CR LF file that is kept cannot have the LF copy's anchors")
    code, bom = t.json(["check", "bom.py"], cwd=os.path.join(eol, "asis"))
    if ident(bom, full) != ident(base, full) or (bom.get("files") or [{}])[0].get("bom") is not True:
        out.append("a copy with a byte order mark must give the same hashes and anchors, and say `bom`")
    code, latin = t.json(["check", "latin.py"], cwd=os.path.join(eol, "asis"))
    hashes = lambda doc: [(f["name"], f["hash"], f["shape"]) for file in doc.get("files", ()) for f in file["functions"]]      # its lines are one further down
    if hashes(latin) != hashes(base) or (latin.get("files") or [{}])[0].get("encoding") not in ("iso-8859-1", "latin-1"):
        out.append("a latin-1 copy with a PEP 263 cookie must give the same core-tree hashes")
    code, raw, _ = t.raw(["check", "words.py", "--json"], cwd=fx["plain"])
    try:
        text = raw.decode("utf-8")
        if "å / b" not in text or b"\r" in raw or "\\u" in text:
            out.append("JSON output must be UTF-8 with LF and unescaped text")
    except UnicodeDecodeError:
        out.append("JSON output is not UTF-8")
    code, raw, _ = t.raw(["check", "words.py"], cwd=fx["plain"], env={"LC_ALL": "C", "LANG": "C"})
    if "å / b" not in raw.decode("utf-8", "replace"):
        out.append("the human form must be UTF-8 whatever the locale")
    other = "SAMPLE.PY" if os.path.exists(os.path.join(fx["plain"], "SAMPLE.PY")) else "sample.py"      # a file system that ignores case
    code, doc = t.json(["check", os.path.join(".", "sample.py"), "sample.py", other, os.path.join(fx["plain"], "sample.py")], cwd=fx["plain"])
    if [f["path"] for f in doc.get("files", ())] != ["sample.py"]:
        out.append(f"one file given four ways must be read once and printed with forward slashes: {[f['path'] for f in doc.get('files', ())]}")
    return out


def check_index(t, fx, url=None):
    out = []
    where = url or fx["index"]
    env = {"XDG_CACHE_HOME": fx["cache"]}
    code, doc = t.json(["check", "sample.py", "edited.py", "--index", where], cwd=fx["plain"], env=env)
    fns = functions(doc)
    st = lambda file, name: (fns.get((file, name), {}).get("index") or {}).get("status")
    want = {"half": "validated", "mean": "validated", "total": "validated", "first": "validated", "ratio": "partly validated",
            "Ring.at": "recorded", "scale": "not found", "outer": "not found"}
    got = {k: st("sample.py", k) for k in want}
    if got != want:
        out.append(f"exact lookups: {got}, expected {want}")
    for name, why in (("half", "a changed constant"), ("total", "a renamed local variable")):
        f = fns.get(("edited.py", name), {})
        if st("edited.py", name) != "not found" or any(s["status"] == "validated" for s in f.get("sites", ())):
            out.append(f"{name} with {why} is another tree and must not be validated: {st('edited.py', name)}")
        sim = (f.get("index") or {}).get("similar", [])
        if not sim or sim[0]["name"] != name or any(s.get("marker") != "similar, not validated" for s in sim):
            out.append(f"{name} with {why}: the original must be listed first among the similar ones, each marked `similar, not validated`")
    for name, grade in (("mean", "guessed"), ("total", "guessed"), ("half", "declared"), ("first", "none")):
        blk = fns.get(("sample.py", name), {}).get("index") or {}
        if blk.get("grade") != grade or blk.get("guessed") is not (grade == "guessed") or any(r.get("guessed") is not (r.get("grade") == "guessed") for r in blk.get("validations", [{}])):
            out.append(f"{name}: grade {blk.get('grade')}, guessed {blk.get('guessed')}; expected {grade}")
    site = lambda name: (fns.get(("sample.py", name), {}).get("sites") or [{}])[0]
    if (site("mean").get("status"), site("mean").get("grade"), site("mean").get("guessed")) != ("validated", "guessed", True):
        out.append(f"mean's site must be validated and flagged guessed: {site('mean').get('status')}, {site('mean').get('grade')}, {site('mean').get('guessed')}")
    if (site("half").get("status"), site("half").get("grade")) != ("validated", "declared"):
        out.append("half's site must be validated under a declared grade")
    if (site("ratio").get("status"), site("ratio").get("moved_to_caller")) != ("validated", True):
        out.append("ratio's site is moved to the caller in the index and must say so")
    if site("first").get("status") != "planned" or (fns.get(("sample.py", "first"), {}).get("index") or {}).get("validations", [{}])[0].get("sites_matched") is not False:
        out.append("first: a row whose lines do not match is shown for the function and gives no site a word")
    code, text, _ = t.raw(["check", "sample.py", "--index", where], cwd=fx["plain"], env=env)
    text = text.decode("utf-8", "replace")
    for name in ("mean", "total"):
        block = text.split(f"\n  {name}  ")[1].split("\n  ")[0] if f"\n  {name}  " in text else ""
        if "GUESSED" not in block.split("\n")[0] or "validated under GUESSED" not in block:
            out.append(f"the human form must say GUESSED for {name}, on the function and on its site")
    return out


def check_index_failures(t, fx, server):
    out = []
    env = {"XDG_CACHE_HOME": fx["cache"] + "-failures"}
    plain = fx["plain"]
    cases = [("a closed port", "http://127.0.0.1:9/none", "index unreachable"), ("a folder that is not there", os.path.join(WORK, "nowhere"), "index unreachable"),
             ("a folder that is not an index", plain, "index error"), ("a server without the index", server.url + "/nothing-here", "index error")]
    for what, where, want in cases:
        code, doc = t.json(["check", "sample.py", "--index", where], cwd=plain, env=env)
        got = {(f.get("index") or {}).get("status") for f in functions(doc).values()}
        if code != 0 or got != {want}:
            out.append(f"{what}: exit {code}, statuses {sorted(map(str, got))}; expected {want} for every function, never `not found`")
        code, doc = t.json(["lookup", fx["hash"]["half"], "--index", where], cwd=plain, env=env)
        if (doc.get("index") or {}).get("status") != want:
            out.append(f"lookup against {what}: {(doc.get('index') or {}).get('status')}, expected {want}")
    code, doc = t.json(["check", "sample.py", "--index", fx["index_broken"]], cwd=plain, env=env)      # the shard of `half` is gone
    got = (functions(doc).get(("sample.py", "half"), {}).get("index") or {}).get("status")
    if got != "index error":
        out.append(f"an index without the shard of a hash: {got}, expected index error")
    code, doc = t.json(["lookup", fx["hash"]["half"], "--index", fx["index_broken"]], cwd=plain, env=env)
    if (doc.get("index") or {}).get("status") != "index error":
        out.append(f"lookup in an index without the shard: {(doc.get('index') or {}).get('status')}")
    code, doc = t.json(["check", "sample.py"], cwd=plain)
    if {(f.get("index") or {}).get("status") for f in functions(doc).values()} != {"no index configured"}:
        out.append("without --index every function must say `no index configured`")
    code, doc = t.json(["check", "sample.py"], cwd=plain, env={info.ENV_INDEX: fx["index"]})
    if (functions(doc).get(("sample.py", "half"), {}).get("index") or {}).get("status") != "validated":
        out.append(f"${info.ENV_INDEX} must configure the index")
    return out


def check_cache(t, fx, server):
    out = []
    cache = fx["cache"] + "-http"
    shutil.rmtree(cache, ignore_errors=True)
    env = {"XDG_CACHE_HOME": cache}
    head = lambda doc: (doc.get("header") or {}).get("index") or {}
    stored = lambda: sorted(os.path.relpath(os.path.join(d, f), cache) for d, _, fs in os.walk(cache) for f in fs)
    code, one = t.json(["check", "sample.py", "--index", server.url, "--no-cache"], cwd=fx["plain"], env=env)
    if stored() or head(one).get("from_cache") != 0:
        out.append(f"--no-cache wrote {len(stored())} files to the cache or read from it")
    code, two = t.json(["check", "sample.py", "--index", server.url], cwd=fx["plain"], env=env)
    kept = stored()
    if not kept or not all(p.split(os.sep)[0] == info.NAME for p in kept):
        out.append(f"the cache must be filled below $XDG_CACHE_HOME/{info.NAME}: {kept[:3]}")
    code, three = t.json(["check", "sample.py", "--index", server.url], cwd=fx["plain"], env=env)
    if not (head(three).get("from_cache", 0) > 0 and head(three).get("requests", 99) < head(two).get("requests", 0)):
        out.append(f"the second run must read shards from the cache: requests {head(two).get('requests')} then {head(three).get('requests')}, from the cache {head(three).get('from_cache')}")
    if blank(one)["files"] != blank(three)["files"]:
        out.append("answers from the cache differ from answers from the server")
    code, four = t.json(["check", "sample.py", "--index", server.url, "--no-cache"], cwd=fx["plain"], env=env)
    if head(four).get("from_cache") != 0 or head(four).get("requests") != head(one).get("requests"):
        out.append("--no-cache must not read the cache that is there")
    return out


def check_statuses(t, fx):
    out = []
    plain = fx["plain"]
    code, doc = t.json(["check", "sample.py"], cwd=plain)
    statuses = {s["status"] for f in functions(doc).values() for s in f["sites"]}
    if not statuses <= {"planned", "unknown", "not tried", "no obligation"} or "planned" not in statuses:
        out.append(f"without a kernel and without an index the statuses are {sorted(statuses)}")
    head = doc.get("header") or {}
    if head.get("judged_locally") is not False or "nothing was judged locally" not in str(head.get("judgement")):
        out.append("the header must say that nothing was judged locally")
    code, text, _ = t.raw(["check", "sample.py"], cwd=plain)
    if b"NOTHING WAS JUDGED LOCALLY" not in text or b"proved" in text:
        out.append("the human form must say that nothing was judged locally, and call nothing proved")
    for f in functions(doc).values():
        for s in f["sites"]:
            if s["status"] == "planned" and (s.get("grade") not in ("none", "declared", "guessed") or s.get("guessed") is not (s["grade"] == "guessed")):
                out.append(f"{f['name']}: a planned site without its grade")
    return out


def check_exit(t, fx):
    out = []
    plain = fx["plain"]
    runs = [(["check", "sample.py"], 0), (["check", "sample.py", "--fail-on", "unknown"], 1), (["check", "words.py", "--fail-on", "unknown"], 0),
            (["check", "words.py", "--fail-on", "unvalidated"], 1), (["check", "words.py", "--fail-on", "guessed"], 1),
            (["check", "../bad/broken.py"], 0), (["check", "../bad/broken.py", "--fail-on", "unvalidated"], 1), (["check", "../bad/broken.py", "--fail-on", "unknown"], 0),
            (["check", "nothing-here.py"], 2), (["check"], 2), (["frobnicate"], 2), (["check", "sample.py", "--fail-on", "sometimes"], 2),
            (["explain", "sample.py"], 2), (["lookup", "xyz"], 2), (["check", "Other.h"], 0)]
    for argv, want in runs:
        code, doc = t.json(argv, cwd=plain)
        if code != want:
            out.append(f"{' '.join(argv)}: exit {code}, expected {want}")
        if want == 2 and (doc.get("error") or {}).get("kind") != "usage":
            out.append(f"{' '.join(argv)}: no JSON usage error object")
        if want in (0, 1) and (doc.get("exit") or {}).get("code") != want:
            out.append(f"{' '.join(argv)}: the document's exit code is {(doc.get('exit') or {}).get('code')}")
    code, doc = t.json(["check", "."], cwd=fx["bad"])
    got = {f["path"]: f["status"] for f in doc.get("files", ())}
    if got != {"broken.py": "syntax error", "Other.h": "language not supported in this build"}:
        out.append(f"file statuses: {got}")
    return out


def check_root(t, fx):
    """A repository inside a folder that has a pyproject.toml of its own: --project takes the repository and nothing around it."""
    outer = os.path.join(WORK, "fx", "outer")
    inner = os.path.join(outer, "deps", "inner")
    write(os.path.join(outer, "pyproject.toml"), "[project]\nname = 'outer'\n")
    write(os.path.join(outer, "around.py"), "def around(a):\n    return a\n")
    write(os.path.join(inner, "pkg", "one.py"), "def one(a: int) -> int:\n    return a + 1\n")
    if not os.path.isdir(os.path.join(inner, ".git")):
        git(inner, "init", "-q")
    code, doc = t.json(["check", "pkg/one.py", "--project"], cwd=inner)
    root = ((doc.get("project") or doc.get("checked_with") or {}).get("root") or "") if isinstance(doc, dict) else ""
    root = root or next(iter(re.findall(r'"root": "([^"]*)"', json.dumps(doc))), "")
    return [] if code == 0 and os.path.realpath(root) == os.path.realpath(inner) else [f"exit {code}, the root is {root!r} and not the inner repository"]


def check_crash(t, fx):
    code, doc = t.json(["check", "sample.py"], cwd=fx["plain"])
    ok = code == 0 or (code == 3 and (doc.get("error") or {}).get("kind") == "internal" and doc.get("schema") == info.SCHEMA)
    return [] if ok else [f"exit {code} without a JSON error object of the kind `internal`"]


def check_crash_planted(t, fx):
    code, doc = t.json(["check", "sample.py"], cwd=fx["plain"])
    return [] if code == 3 and (doc.get("error") or {}).get("kind") == "internal" else [f"a failing tool must exit 3 with a JSON error object; exit {code}"]


def check_selftest(t, fx):
    with open(os.path.join(HERE, "sample", "expected.json"), encoding="utf-8") as f:
        pinned = json.load(f)["sample_sha256"]
    code, doc = t.json(["self-test"])
    out = [] if code == 0 and doc.get("ok") is True and doc.get("pinned") is True else [f"self-test: exit {code}, failing: {[c['name'] for c in doc.get('checks', ()) if not c['ok']]}"]
    if doc.get("sample_sha256") != pinned:
        out.append(f"the sample hash is {doc.get('sample_sha256')}, pinned {pinned}")
    code, text, _ = t.raw(["self-test"])
    if f"sample-hash: {pinned}".encode() not in text:
        out.append("the human form of self-test must print `sample-hash: ` and the pinned hash")
    return out


def check_alone(t, fx):
    """Without --index no command opens a network connection: the same file runs with every socket refused."""
    guard = ("import runpy, socket, sys\n"
             "def no(*a, **k): raise SystemExit('NETWORK USED')\n"
             "class Refused(socket.socket):\n    __init__ = no\n"
             "socket.socket = Refused; socket.create_connection = socket.getaddrinfo = no\n"
             "sys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
    out, env = [], {k: v for k, v in os.environ.items() if k != "RTCHECK_INDEX"}
    run = lambda *argv: subprocess.run([sys.executable, "-I", "-c", guard, t.pyz, *argv], cwd=fx["plain"], env=env, capture_output=True, text=True)
    for argv in (["self-test"], ["check", "sample.py", "--json"], ["check", "sample.py", "--project", ".", "--json"], ["types", "sample.py"], ["similar", "sample.py::half", "--json"], ["version"]):
        p = run(*argv)
        if p.returncode or "NETWORK USED" in p.stdout + p.stderr:
            out.append(f"{' '.join(argv)} without a network: exit {p.returncode} {(p.stdout + p.stderr)[-200:]}")
    if "NETWORK USED" not in (lambda p: p.stdout + p.stderr)(run("check", "sample.py", "--index", "http://127.0.0.1:9/")):
        out.append("the guard does not see a connection, so this check would show nothing")
    return out


def check_jobs(t, fx):
    code, one = t.json(["check", ".", "--index", fx["index"]], cwd=fx["plain"])
    code2, two = t.json(["check", ".", "--index", fx["index"], "--jobs", "2"], cwd=fx["plain"])
    a, b = blank(one), blank(two)
    a["header"].pop("jobs", None)
    out = [] if (two.get("header") or {}).get("jobs") == 2 else [f"--jobs 2 ran with {(two.get('header') or {}).get('jobs')} worker(s)"]
    b.get("header", {}).pop("jobs", None)
    return out + ([] if a == b and code == code2 == 0 else ["--jobs 2 gives another document than one process"])


# ---------------------------------------------------------------- the build

def check_build(fault=None):
    out = []
    a = B.build(os.path.join(WORK, "b1", "a.pyz"), SOURCE, say=lambda *x: None, fault=fault)
    if fault:
        import time
        time.sleep(0.01)
    b = B.build(os.path.join(WORK, "b2", "other-name.pyz"), SOURCE, say=lambda *x: None, fault=fault)
    if a["sha256"] != b["sha256"]:
        out.append(f"two builds of the same inputs differ: {a['sha256'][:16]} and {b['sha256'][:16]}")
    with open(a["path"], "rb") as f:
        raw = f.read()
    if not raw.startswith(b"#!/usr/bin/env python3\n"):
        out.append("the zipapp has no interpreter line")
    for needle in (REPO.encode(), os.path.expanduser("~").encode(), str(os.getpid()).encode() + b".tmp"):
        if needle in raw:
            out.append(f"the zipapp holds a path of this machine: {needle[:40]!r}")
    with zipfile.ZipFile(a["path"]) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if names != sorted(names) or any(i.date_time != (1980, 1, 1, 0, 0, 0) or i.compress_type != zipfile.ZIP_STORED or i.create_system != 3 for i in infos):
            out.append("the zipapp's entries are not sorted, stored and dated 1980-01-01")
        extra = [n for n in names if not n.startswith(("app/", "shared/", "pyport/", "index/", "goport/", "javaport/", "cport/")) and n != "__main__.py"]
        if extra or any(n.endswith((".pyc", ".DS_Store")) for n in names):
            out.append(f"the zipapp holds files that are not listed: {extra[:4]}")
    return out


def check_other_pythons(pyz):
    """The same sample hash on the other Python versions that are installed here (3.12 or later)."""
    out, seen = [], []
    with open(os.path.join(HERE, "sample", "expected.json"), encoding="utf-8") as f:
        pinned = json.load(f)["sample_sha256"]
    for v in ("3.12", "3.13", "3.14", "3.15"):
        exe = shutil.which("python" + v)
        if not exe or v == "%d.%d" % sys.version_info[:2]:
            continue
        code, doc = Tool(pyz, python=exe).json(["self-test"])
        seen.append(v)
        if code != 0 or doc.get("sample_sha256") != pinned:
            out.append(f"python {v}: exit {code}, sample hash {doc.get('sample_sha256')}, failing {[c['name'] for c in doc.get('checks', ()) if not c['ok']]}")
        other = os.path.join(WORK, "b" + v, info.NAME + ".pyz")                 # and that Python builds the same bytes
        p = subprocess.run([exe, "-I", os.path.join(HERE, "build.py"), "--out", other, "--source", SOURCE, "--quiet"], capture_output=True)
        with open(pyz, "rb") as f:
            mine = hashlib.sha256(f.read()).hexdigest()
        if p.returncode != 0 or not os.path.exists(other):
            out.append(f"python {v} does not build the zipapp: {p.stderr.decode('utf-8', 'replace')[-300:]}")
        else:
            with open(other, "rb") as f:
                theirs = hashlib.sha256(f.read()).hexdigest()
            if theirs != mine:
                out.append(f"python {v} builds other bytes: {theirs[:16]}, here {mine[:16]}")
    for seed in ("0", "1", "4242"):
        code, text, _ = Tool(pyz).raw(["self-test"], env={"PYTHONHASHSEED": seed})
        if f"sample-hash: {pinned}".encode() not in text:
            out.append(f"another sample hash under hash seed {seed}")
    return out, seen


def check_real_index(pyz):
    """Against the index of the standard library in scratch/index2, if it is there and is of this Python: the rows
    of the survey are found by hash and matched site by site. None: skipped."""
    import sysconfig
    static = os.path.join(REPO, "scratch", "index2", "out", "static")
    lib = sysconfig.get_paths()["stdlib"]
    if not os.path.isfile(os.path.join(static, "meta.json.gz")):
        return None
    import gzip
    with gzip.open(os.path.join(static, "meta.json.gz")) as f:
        if json.load(f)["sources"][0].get("ref") != "v" + ".".join(map(str, sys.version_info[:3])):
            return None
    code, doc = Tool(pyz).json(["check", os.path.join(lib, "statistics.py"), "--index", static, "--similar", "0"])
    fns = {f["name"]: f for file in doc.get("files", ()) for f in file["functions"]}
    out = []
    pv, hm = fns.get("pvariance", {}), fns.get("harmonic_mean", {})
    if (pv.get("index") or {}).get("status") != "validated" or (pv.get("index") or {}).get("guessed") is not True or pv.get("hash", "")[:16] != "50c7f121414b6301":
        out.append(f"statistics.pvariance must be validated under a guessed grade: {(pv.get('index') or {}).get('status')}")
    if (hm.get("index") or {}).get("status") != "partly validated" or [s["status"] for s in hm.get("sites", ())] != ["validated", "unknown", "validated"]:
        out.append(f"statistics.harmonic_mean: {(hm.get('index') or {}).get('status')}, sites {[s['status'] for s in hm.get('sites', ())]}")
    rows = [r for f in fns.values() for r in (f.get("index") or {}).get("validations", ())]
    if not rows or not all(r.get("sites_matched") for r in rows):
        out.append(f"{sum(not r.get('sites_matched') for r in rows)} of {len(rows)} rows of the survey are not matched site by site")
    return out


# ---------------------------------------------------------------- running them

def record(name, problems):
    RESULTS.append((name, not problems, "; ".join(problems[:3])))
    print(("ok    " if not problems else "FAIL  ") + name + ("" if not problems else "\n        " + "\n        ".join(problems[:4])), flush=True)


def caught(name, fault, problems):
    RESULTS.append((f"planted fault `{fault}` is caught by: {name}", bool(problems), "the check did not notice the fault"))
    print(("ok    " if problems else "FAIL  ") + f"planted fault `{fault}` is caught by: {name}" + (f"   ({problems[0][:110]})" if problems else "   NOT NOTICED"), flush=True)


def main():
    global SOURCE
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    SOURCE = sys.argv[sys.argv.index("--source") + 1] if "--source" in sys.argv else "worktree"
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    try:
        pyz = os.path.join(WORK, "dist", info.NAME + ".pyz")
        try:
            B.build(pyz, SOURCE, say=lambda *x: None)
            record(f"the sources ({SOURCE}) give the pinned hashes of the fixed sample, and the zipapp builds", [])
        except B.BuildError as e:
            record(f"the sources ({SOURCE}) give the pinned hashes of the fixed sample, and the zipapp builds", [str(e)])
            if SOURCE != "worktree":
                return finish()
            SOURCE = "HEAD"
            print("      the other checks run on the last commit's shared/, pyport/, index/ (cli/ from the working tree)", flush=True)
            B.build(pyz, SOURCE, say=lambda *x: None)
        read_repo, read_cli = B.readers(SOURCE)
        stage = os.path.join(WORK, "stage")
        with zipfile.ZipFile(pyz) as z:                 # the driver runs the same sources with the same build record
            record_py = z.read("app/_built.py")
        B.stage(info.source_entries(read_repo, read_cli) + [("index/build.py", read_repo("index/build.py")), ("app/_built.py", record_py)], stage)
        fx = make_fixtures(stage)
        fx["repo_staged"] = os.path.join(WORK, "fx", "repo-staged")
        shutil.copytree(fx["repo"], fx["repo_staged"])
        git(fx["repo_staged"], "add", "-A")
        fx["index_broken"] = os.path.join(WORK, "fx", "index-broken")
        shutil.copytree(fx["index"], fx["index_broken"])
        from index import store as S
        os.remove(os.path.join(fx["index_broken"], "static", *S.valid_name(bytes.fromhex(fx["hash"]["half"])).split("/")))
        server = Server(os.path.join(fx["index"], "static"))
        t = Tool(pyz)
        plan = [("schema: every command's JSON and the human form equal the golden files", lambda t: check_schema(t, fx), ["schema_changed", "planned_is_proved"]),
                ("diff: exactly the functions whose tree changed", lambda t: check_diff(t, fx), ["diff_by_text"]),
                ("staged: the staged version against HEAD", lambda t: check_staged(t, fx), []),
                ("bytes: CR LF, byte order mark, PEP 263 cookie, UTF-8 output, one file once", lambda t: check_bytes(t, fx), ["crlf_kept"]),
                ("index (folder): validations only on an exact hash; guessed grades flagged", lambda t: check_index(t, fx), ["shape_fallback", "guessed_unflagged", "guessed_as_declared"]),
                ("index (http): the same answers from a static server", lambda t: check_index(t, fx, server.url), []),
                ("index failures are `index unreachable` or `index error`, never `not found`", lambda t: check_index_failures(t, fx, server), ["failure_is_not_found"]),
                ("cache: used below the platform's cache folder, and not with --no-cache", lambda t: check_cache(t, fx, server), ["always_cached"]),
                ("statuses: nothing is proved without a kernel; the header says so", lambda t: check_statuses(t, fx), ["planned_is_proved"]),
                ("alone: no command opens a connection unless --index asks for one", lambda t: check_alone(t, fx), []),
                ("exit statuses 0, 1 (--fail-on), 2 (usage, with a JSON error object)", lambda t: check_exit(t, fx), []),
                ("--project stays inside the project's own git repository", lambda t: check_root(t, fx), ["climbs"]),
                ("exit status 3 with a JSON error object when the tool fails", lambda t: check_crash(t, fx), []),
                ("self-test passes and prints the pinned sample hash", lambda t: check_selftest(t, fx), ["other_hashing"]),
                ("--jobs 2 (spawn) gives the same document", lambda t: check_jobs(t, fx), [])]
        mfx = TM.make(WORK)
        plan += [(name, lambda t, fn=fn: fn(t, mfx), faults) for name, fn, faults in TM.PLAN]
        if not UPDATE:
            record("build: two builds are the same bytes; nothing of this machine is in the archive", check_build())
            caught("build: two builds are the same bytes", "the moment of the build in the record", check_build("clock"))
        def safe(fn, tool):
            try:
                return fn(tool)
            except Exception as e:                      # a document so broken that the check could not read it
                return [f"the check could not read the tool's answer: {type(e).__name__}: {e}"]
        for name, fn, faults in plan:
            if only and only not in name:
                continue
            record(name, safe(fn, t))
            if UPDATE:
                continue
            if faults:
                clean = safe(fn, Tool(stage=stage, fault="none"))
                if clean:
                    record(f"the driver without a fault passes: {name}", clean)
                    continue
            for fault in faults:
                caught(name, fault, safe(fn, Tool(stage=stage, fault=fault)))
        if not UPDATE and not only:
            record("a tool that fails (planted) exits 3 with a JSON error object", check_crash_planted(Tool(stage=stage, fault="crash"), fx))
            problems, seen = check_other_pythons(pyz)
            record(f"the same sample hash under three hash seeds, and the same hash and the same zipapp bytes with the other Pythons found here ({', '.join(seen) or 'none found'})", problems)
            real = check_real_index(pyz)
            if real is None:
                print("SKIP  the standard-library index of scratch/index2 is not here, or is of another Python version", flush=True)
            else:
                record("the standard-library index: the survey's rows are found by hash and matched site by site (statistics.py)", real)
        server.stop()
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(WORK, ignore_errors=True)
    return finish()


def finish():
    bad = [r for r in RESULTS if not r[1]]
    faults = [r for r in RESULTS if r[0].startswith("planted fault")]
    print(f"\n{len(RESULTS) - len(faults)} checks, {len(faults)} planted faults; {len(bad)} failed"
          + (" (golden files were written: review them)" if UPDATE else ""), flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
