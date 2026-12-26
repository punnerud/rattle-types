"""rattle-types: one type system for 29 languages.

    rattle-types [check] [PATH...]          check the rattle lines below these folders (default: here)
    rattle-types run [PATH...] -- COMMAND   check, and only then run your own build or tests
    rattle-types init                       write rattle.types, the merge driver and the GitHub workflow into this repository
    rattle-types merge-check A B            would these two branches collide? By function, not by line
    rattle-types merge BRANCH               merge it, if they do not collide
    rattle-types claim FILE::FUNCTION ...   say what you work on, so that nobody else takes it (--as NAME, --note TEXT, --hours N)
    rattle-types claims                     who works on what, in all worktrees of this clone
    rattle-types release [TARGET ...]       give it back (nothing named: all of yours)
    rattle-types prs                        in GitHub Actions: this pull request against the other open ones
    rattle-types merge-file O A B PATH      git's merge driver (init sets it up)
    rattle-types translate FILE --to java   write the proved functions of a file in another language (--out PATH)
    rattle-types translate FILE --to neural write them as neural networks (environment: PyTorch)
    rattle-types languages                  the languages, and the ending of their files
    rattle-types go build ...               and every other command of the older tool: `rattle-types help-all`

    --json            the answer for programs          --no-cache        check everything afresh
    --as NAME         who you are; or RATTLE_TYPES_AGENT, or git's user.name
    --full            let AnTT, Rattle's proof checker, judge every proof (fetched the first time; Apple silicon and x86 Linux)
    --antt PATH --rattle DIR                           the same with a Rattle of your own

Status 0: nothing to say. 1: something is wrong, or the branches collide. 2: the question could not be answered.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

from . import agents, cache, check, merge
from .profiles import ALL, BY

SKIP = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".tox", ".mypy_cache", "target", "build", "dist", "scratch", "vendor"}
VALUES = ("--antt", "--rattle", "--as", "--note", "--hours", "--to", "--out", "--cost")


class Usage(Exception):
    pass


def walk(paths):
    for p in paths:
        if os.path.isfile(p):
            yield p
            continue
        if not os.path.isdir(p):
            raise Usage(f"{p}: no such file or folder")
        for d, ds, fs in os.walk(p):
            ds[:] = sorted(x for x in ds if x not in SKIP and not x.startswith("."))
            for f in sorted(fs):
                yield os.path.normpath(os.path.join(d, f))


ENDINGS = {e for p in ALL for e in p.ext}


def read(paths):
    out = []
    for path in dict.fromkeys(walk(paths)):
        if os.path.splitext(path)[1].lower() in ENDINGS:
            with open(path, "rb") as f:
                out.append((path, f.read()))
    return out


def asked(judge):
    from app import gobuild, native

    def findings(p):
        m = gobuild.Text(check.rules(p))
        return lambda u, tree: native.GO.findings(m, {"qualname": u.name, "line": u.line, "tree": tree}, judge)
    return findings


def run(files, kept, judge=None, project=None):
    """All languages of these files: {"problems", "warnings", "languages"}."""
    project = project or check.Project()
    by, doc = {}, {"problems": [], "warnings": [], "trusted": [], "languages": {}}
    findings = asked(judge)
    for path, data in files:
        p = check.language_of(path, data)
        if p is not None:
            by.setdefault(p.name, []).append((path, data))
    for name, some in sorted(by.items()):
        p = BY[name]
        out, facts = check.Checked(p, some, project, kept.around(name, findings(p))).run()
        doc["problems"] += out
        doc["warnings"] += facts["warnings"]
        doc["trusted"] += facts["trusted"]
        if facts["covered"] or facts["trusted"] or facts["weak"] or out:
            doc["languages"][p.title] = {"files": facts["files"], "covered": facts["covered"], "functions": facts["functions"]}
    doc["problems"] += project.problems
    for k in ("problems", "warnings"):
        doc[k] = sorted(set(doc[k]))
    return doc


def keeper(opts):
    if "--no-cache" in opts:
        return cache.Off()
    return cache.Cache(url=os.environ.get("RATTLE_TYPES_CACHE_URL"), token=os.environ.get("RATTLE_TYPES_CACHE_TOKEN"), judge="antt" if opts.get("--antt") else "")


class Judge:
    def __init__(self, opts):
        self.opts, self.antt = opts, None

    def __enter__(self):
        if self.opts.get("--antt"):
            from types import SimpleNamespace

            from app import gobuild
            self.with_ = gobuild.kernel(SimpleNamespace(antt=self.opts["--antt"], rattle=self.opts.get("--rattle")))
            self.with_ = self.with_ if hasattr(self.with_, "__enter__") else __import__("contextlib").contextmanager(lambda: self.with_)()
            self.antt = self.with_.__enter__()
        return self.antt

    def __exit__(self, *x):
        if self.antt is not None:
            self.with_.__exit__(*x)


def full(opts):
    """--full: AnTT and the libraries it needs, fetched once (tools/get_rattle.py), with its own cache kept from run to run."""
    import contextlib
    import importlib.util
    home = os.environ.get("RATTLE_TYPES_RATTLE") or os.path.join(cache.user_folder(), "full")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("get_rattle", os.path.join(here, "tools", "get_rattle.py"))
    get = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(get)
    into = os.path.join(home, "rattle")
    antt = os.path.join(into, *get.ANTT)
    if not os.path.isfile(antt):
        os.makedirs(home, exist_ok=True)
        try:
            with contextlib.redirect_stdout(sys.stderr):
                get.main(["--into", into])
        except (SystemExit, OSError, subprocess.CalledProcessError) as e:
            raise Usage(f"--full: Rattle could not be fetched: {e}. On another system, let GitHub Actions do the full check") from None
    os.environ.setdefault("ANTT_CACHE_DIR", os.path.join(home, "antt-cache"))
    opts["--antt"], opts["--rattle"] = antt, into


def cmd_check(args, opts):
    if "--full" in opts:
        full(opts)
    files, kept = read(args or ["."]), keeper(opts)
    with Judge(opts) as judge:
        doc = run(files, kept, judge)
    cache.warn(kept)
    if "--json" in opts:
        place = lambda xs: [dict(file=f, line=l, column=c, what=w) for f, l, c, w in xs]
        print(json.dumps({"tool": "rattle-types", "problems": place(doc["problems"]), "warnings": place(doc["warnings"]), "trusted": [dict(file=f, line=l, name=n, why=w) for f, l, n, w in doc["trusted"]],
                          "languages": doc["languages"], "judged_by": "AnTT" if opts.get("--antt") else None, "cache": {"here": kept.hits, "remote": kept.remote, "checked": kept.misses}}, indent=1))
        return 1 if doc["problems"] else 0
    for f, l, c, w in doc["problems"]:
        print(f"{f}:{l}:{c}: {w}")
    for f, l, c, w in doc["warnings"]:
        print(f"{f}:{l}:{c}: warning: {w}")
    for f, l, n, why in doc["trusted"]:
        print(f"trusted, not checked: {f}:{l}: {n} ({why})")
    for name, x in doc["languages"].items():
        print(f"{name}: {x['covered']} of {x['functions']} functions {'are covered' if not doc['problems'] else 'are looked at'}")
    if not doc["languages"]:
        print("no function here has a rattle line")
    by = ", every proof judged by AnTT" if opts.get("--antt") else ""
    print(f"{len(doc['problems'])} problem(s)" if doc["problems"] else "ok" + by)
    return 1 if doc["problems"] else 0


# ---------------------------------------------------------------- git

def git(*args, data=None, ok=True):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], input=data, capture_output=True)
    if r.returncode and ok:
        raise Usage(f"git {' '.join(args[:3])}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout if ok or r.returncode == 0 else None


def tree(rev, only):
    """{path: bytes} of the files of a commit that a merge can touch: every one in `only`, and all that hold a language's text."""
    names = {}
    for e in git("ls-tree", "-r", "-z", "--full-tree", rev).split(b"\0"):
        if e:
            head, _, path = e.partition(b"\t")
            mode, kind, sha = head.split()
            path = path.decode("utf-8", "surrogateescape")
            if kind == b"blob" and mode != b"120000" and (path in only or os.path.splitext(path)[1].lower() in ENDINGS or path.rsplit("/", 1)[-1] == "rattle.types"):
                names[path] = sha
    raw, out, i = git("cat-file", "--batch", data=b"\n".join(names.values()) + b"\n"), {}, 0
    for path in names:
        end = raw.index(b"\n", i)
        size = int(raw[i:end].split()[2])
        out[path] = raw[end + 1:end + 1 + size]
        i = end + size + 2
    return out


class Tree(check.Project):
    """rattle.types out of a commit, not off the disk."""

    def __init__(self, files):
        super().__init__()
        self.files = files

    def of(self, path):
        folder = os.path.dirname(path)
        while f"{folder}/rattle.types".lstrip("/") not in self.files and folder:
            folder = os.path.dirname(folder)
        p = f"{folder}/rattle.types".lstrip("/")
        if p not in self.seen:
            types, strict = {}, []
            if p in self.files:
                bad, strict = check.read_types(self.files[p].decode("utf-8", "replace"), p, types)
                self.problems += bad
            self.seen[p] = types, strict, folder
        types, strict, folder = self.seen[p]
        name = path[len(folder):].lstrip("/")
        return types, any(check.matches(name, s) for s in strict), name


def collide(a, b, kept):
    """What happens if these two commits are merged."""
    base = git("merge-base", a, b, ok=False)
    if base is None:
        raise Usage(f"{a} and {b} have no commit in common")
    base = base.decode().strip()
    changed = lambda x: {p for p in git("diff", "--name-only", "-z", "--no-renames", base, x).decode("utf-8", "surrogateescape").split("\0") if p}
    only = changed(a) | changed(b)
    o, x, y = (tree(r, only) for r in (base, a, b))

    def problems(files):
        got = run(sorted((p, d) for p, d in files.items() if os.path.splitext(p)[1].lower() in ENDINGS), kept, None, Tree(files))
        return got["problems"]
    return merge.three(o, x, y, problems)


def cmd_merge_check(args, opts):
    if len(args) != 2:
        raise Usage("merge-check needs two branches or commits")
    kept = keeper(opts)
    os.chdir(git("rev-parse", "--show-toplevel").decode().rstrip("\n"))
    got = collide(*args, kept)
    alone, got["stop"] = not got["stop"], [*got["stop"], *got["broken"]]
    if "--json" in opts:
        print(json.dumps({"stop": got["stop"], "through": got["through"]}, indent=1))
    else:
        for x in got["stop"]:
            print(f"stop: {x}")
        for x in got["through"]:
            print(f"goes through: {x}")
        print("ok: they can be merged" if not got["stop"] else "they do not collide, but one of them is broken by itself: correct it first" if alone else "they collide")
    return 1 if got["stop"] else 0


def cmd_merge_file(args, opts):
    """git calls it with %O %A %B %P and wants the merge in %A."""
    if len(args) != 4:
        raise Usage("merge-file needs O A B PATH")
    o, a, b = (open(x, "rb").read() for x in args[:3])
    p = check.language_of(args[3], a)
    try:
        if p is None:
            raise merge.Overlap([])
        got = merge.file3(p, args[3], o, a, b)
    except (merge.Overlap, check.NeedsParser) as e:
        for x in getattr(e, "what", [str(e)]):
            sys.stderr.write(f"rattle-types: {x}\n")
        r = subprocess.run(["git", "merge-file", "-L", "ours", "-L", "base", "-L", "theirs", args[1], args[0], args[2]])
        return 1 if r.returncode or getattr(e, "what", None) else 0
    with open(args[1], "wb") as f:
        f.write(got)
    return 0


def myself():
    """This command, as a line for git."""
    if p := shutil.which("rattle-types"):
        return f'"{p}"'
    return f'"{sys.executable}" -m {os.environ.get("RATTLE_TYPES_MODULE", "anyport.cli")}'


def cmd_merge(args, opts):
    if len(args) != 1:
        raise Usage("merge needs one branch")
    if status := cmd_merge_check(["HEAD", args[0]], {k: v for k, v in opts.items() if k != "--json"}):
        return status
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "attributes"), "w", encoding="utf-8") as f:
            f.write("".join(f"*{e} merge=rattle\n" for e in sorted(ENDINGS)))
        r = subprocess.run(["git", "-c", f"core.attributesFile={os.path.join(d, 'attributes')}", "-c", f"merge.rattle.driver={myself()} merge-file %O %A %B %P", "merge", "--no-edit", args[0]])
    return 1 if r.returncode else 0


def who(opts):
    name = opts.get("--as") or os.environ.get("RATTLE_TYPES_AGENT") or (git("config", "user.name", ok=False) or b"").decode().strip()
    if not name:
        raise Usage("who are you? --as NAME")
    return name


def common():
    top = git("rev-parse", "--show-toplevel").decode().rstrip("\n")
    d = os.path.join(os.getcwd(), git("rev-parse", "--git-common-dir").decode().rstrip("\n"))
    return top, d


def inside(top, target):
    """FILE::FUNCTION with FILE counted from the top of the repository, however either was spelled: a short name of Windows, a link."""
    path, sep, name = target.partition("::")
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(top))
    if rel == ".." or rel.startswith(".." + os.sep):           # a claim there would not meet the claims of this worktree
        raise Usage(f"{path} is not in this worktree: name the file as it lies here")
    return rel + sep + name


def cmd_claim(args, opts):
    if not args:
        raise Usage("claim needs FILE::FUNCTION or FILE")
    top, d = common()
    args = [inside(top, a) for a in args]
    os.chdir(top)
    for a in args:
        if part := re.search(r"::(.+?)[:#@]L?\d+(-L?\d+)?$", a):
            raise Usage(f"{a}: a part of a function is not claimed: claim {a.partition('::')[0]}::{part[1]}")
    made, warn = agents.claim(d, who(opts), args, opts.get("--note", ""), float(opts.get("--hours", agents.HOURS)))
    for c in made:
        print(f"{c['who']} has {c['target']}")
    for w in warn:
        print(f"note: {w}")
    return 0


def cmd_release(args, opts):
    top, d = common()
    args = [inside(top, a) for a in args]
    gone = agents.release(d, who(opts), args)
    for c in gone:
        print(f"free: {c['target']}")
    return 0


def cmd_claims(args, opts):
    top, d = common()
    os.chdir(top)
    got = agents.held(d)
    for c in got:
        c["changed"] = bool(c.get("print")) and agents.print_of(*agents.split(c["target"])) != c["print"]
    if "--json" in opts:
        print(json.dumps(got, indent=1))
    else:
        for c in got:
            print(f"{c['target']}: {c['who']}" + (f" ({c['note']})" if c["note"] else "") + (", changed here since" if c["changed"] else ""))
        if not got:
            print("nobody has claimed anything")
    return 0


def cmd_prs(args, opts):
    """The pull request of this run against the branch it goes to, and against every open pull request with a lower number and the same
    goal. So of two that overlap the first goes through and the second stops."""
    import urllib.request
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        pr = json.load(f).get("pull_request")
    if not pr:
        raise Usage("prs runs in a workflow for pull requests")
    api, repo, token = os.environ.get("GITHUB_API_URL", "https://api.github.com"), os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]
    kept, page, others = keeper(opts), 1, []
    while True:
        q = urllib.request.Request(f"{api}/repos/{repo}/pulls?state=open&per_page=100&page={page}&base={urllib.parse.quote(pr['base']['ref'])}", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(q, timeout=30) as r:
            got = json.load(r)
        others += [x for x in got if x["number"] < pr["number"] and not x["draft"]]
        if len(got) < 100:
            break
        page += 1
    git("fetch", "-q", "origin", f"+refs/heads/{pr['base']['ref']}:refs/rattle/base", *(f"+refs/pull/{n}/head:refs/rattle/{n}" for n in [pr["number"], *(x["number"] for x in others)]))
    lines, bad = [], False
    for ref, name in [("base", f"`{pr['base']['ref']}`"), *((str(x["number"]), f"#{x['number']}") for x in sorted(others, key=lambda x: x["number"]))]:
        got = collide(f"refs/rattle/{pr['number']}", f"refs/rattle/{ref}", kept)
        bad |= bool(got["stop"])
        got["through"] += got["broken"]                        # one of the two fails its own check: that stops it there, and not the other one here
        lines += [f"{'STOP' if got['stop'] else 'ok'}: with {name}", *(f"  - {x}" for x in [*got["stop"], *(f"goes through: {y}" for y in got["through"])])]
    print("\n".join(lines))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("### rattle-types\n\n" + "\n".join(("- " if not x.startswith("  ") else "") + x for x in lines) + "\n")
    return 1 if bad else 0


# ---------------------------------------------------------------- init

TYPES = """# Types for every language in this repository. Use them in a comment above a function:
#
#     rattle: (total: Money, seats: Seats) -> int
#
type Percent = 0 <= self <= 100
type Money   = 0 <= self <= 1000000
type Seats   = 1 <= self <= 500

# In a strict file every function needs a rattle line, and nobody may call it with something that is not checked.
# strict src/money/**
"""
WORKFLOW = """# Written by `rattle-types init`: checks the rattle lines, and stops a pull request that overlaps with one that came before it.
name: rattle-types
on:
  pull_request:
  push:
    branches: [main, master]
permissions:
  contents: read
  pull-requests: read
jobs:
  types:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: punnerud/rattle-types@main
        with:
          full: true          # Rattle's proof checker has to accept every proof
"""


def cmd_init(args, opts):
    os.chdir(git("rev-parse", "--show-toplevel").decode().rstrip("\n"))
    for path, what in (("rattle.types", TYPES), (".github/workflows/rattle-types.yml", WORKFLOW)):
        if os.path.exists(path):
            print(f"{path} is there already, and stays as it is")
            continue
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(what)
        print(f"wrote {path}")
    old = open(".gitattributes", encoding="utf-8").read() if os.path.exists(".gitattributes") else ""
    more = [f"*{e} merge=rattle" for e in sorted(e for p in ALL for e in p.ext) if f"*{e} merge=" not in old and any(f.endswith(e) for f in git("ls-files").decode("utf-8", "replace").splitlines())]
    if more:
        with open(".gitattributes", "a", encoding="utf-8", newline="\n") as f:
            f.write(("" if not old or old.endswith("\n") else "\n") + "\n".join(more) + "\n")
        print(f"wrote {len(more)} line(s) in .gitattributes")
    git("config", "merge.rattle.name", "rattle-types, by function")
    # a program (an editor, say) that does not find the command gets git's own merge, with its marks, and not half a file
    git("config", "merge.rattle.driver", "if command -v rattle-types >/dev/null 2>&1; then rattle-types merge-file %O %A %B %P; else git merge-file -L ours -L base -L theirs %A %O %B; fi")
    print("git merges by function in this clone (others run `rattle-types init` once in theirs)")
    return 0


def cmd_languages(args, opts):
    for p in sorted(ALL, key=lambda p: p.title.lower()):
        print(f"{p.title:16} {' '.join(p.ext)}")
    return 0


def cmd_translate(args, opts):
    """Only what is proved, here and in the other language, is written."""
    from . import translate
    to = opts.get("--to", "").lower()
    to = {"js": "javascript", "ts": "typescript", "golang": "go", "py": "python", "neural": "pytorch", "neural:pytorch": "pytorch", "nn": "pytorch"}.get(to, to)
    if len(args) != 1 or to not in (*translate.TARGETS, "pytorch"):
        raise Usage(f"rattle-types translate FILE --to {'|'.join(translate.TARGETS)}|neural [--out PATH]")
    order = tuple(x for x in opts.get("--cost", "").replace(" ", "").split(",") if x)
    if set(order) - set(translate.COSTS):
        raise Usage(f"--cost takes {','.join(translate.COSTS)}, the first counting most")
    out = opts.get("--out")
    if out and os.path.exists(out):
        raise Usage(f"{out} is there already: nothing is written over")
    if not os.path.isfile(args[0]):
        raise Usage(f"{args[0]} is no file")
    try:
        text, refused, done = translate.network(args[0], Judge(opts)) if to == "pytorch" else translate.translate(args[0], to, Judge(opts), order or translate.COSTS)
    except translate.Refused as e:
        raise Usage(e.why) from None
    for line, name, why in refused:
        print(f"not translated: {args[0]}:{line}: {name}: {why}", file=sys.stderr)
    if done:
        if out:
            with open(out, "w", encoding="utf-8") as f:
                f.write(text)
        else:
            sys.stdout.write(text)
    print(f"{len(done)} function(s) " + ("made into networks" if to == "pytorch" else f"translated to {to} and proved there too") + (f", {len(refused)} not" if refused else ""), file=sys.stderr)
    return 1 if refused else 0


def cmd_run(args, opts):
    """`run [PATH...] -- COMMAND`: the language's own build or test, only when the check says nothing."""
    command = opts["--then"]
    got = cmd_check(args, opts)
    if got:
        print(f"not run: {command[0]}", file=sys.stderr)
        return got
    sys.stdout.flush()
    try:
        return subprocess.call(command)
    except OSError as e:
        raise Usage(f"{command[0]}: {e.strerror or e}")


COMMANDS = {"run": cmd_run, "translate": cmd_translate, "check": cmd_check, "init": cmd_init, "merge-check": cmd_merge_check, "merge-file": cmd_merge_file, "merge": cmd_merge, "claim": cmd_claim, "claims": cmd_claims, "release": cmd_release, "prs": cmd_prs, "languages": cmd_languages}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("go", "explain", "lookup", "similar", "deps", "impact", "guard", "hook", "version", "self-test", "types", "help-all"):
        from app.main import main as older
        sys.argv = ["rattle-types", *(["--help"] if argv[0] == "help-all" else argv)]
        return older()
    if any(x in ("-h", "--help", "help") for x in argv[:1]):
        print(__doc__.strip())
        return 0
    if "--version" in argv[:1]:
        from app import info
        print(f"rattle-types {info.VERSION}")
        return 0
    command = argv.pop(0) if argv and argv[0] in COMMANDS else "check"
    args, opts = [], {}
    if command == "run":                                        # what stands after -- is somebody else's, options and all
        at = argv.index("--") if "--" in argv else len(argv)
        argv, opts["--then"] = argv[:at], argv[at + 1:]
        if not opts["--then"] or "--json" in argv:
            print("rattle-types: run [PATH...] -- COMMAND, for example `rattle-types run -- make`", file=sys.stderr)
            return 2
    while argv:
        x = argv.pop(0)
        if x in VALUES:
            if not argv:
                print(f"rattle-types: {x} needs a value", file=sys.stderr)
                return 2
            opts[x] = argv.pop(0)
        elif x in ("--json", "--no-cache", "--full"):
            opts[x] = True
        elif x.startswith("--"):
            print(f"rattle-types: {x} is not understood; see rattle-types --help", file=sys.stderr)
            return 2
        else:
            args.append(x)
    try:
        return COMMANDS[command](args, opts)
    except agents.Refuse as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    except (Usage, check.NeedsParser) as e:
        print(f"rattle-types: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        if type(e).__name__ != "UsageError":
            raise
        print(f"rattle-types: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:0] = [here, os.path.join(here, "cli")]
    sys.exit(main())
