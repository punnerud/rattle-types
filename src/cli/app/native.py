"""Go, Java, Kotlin and C: the repository's adapters behind the interface of pyadapter.py.

Each language is parsed by its own tool, which is not in the zipapp and must be on the machine:

    Go       the Go toolchain            `go` on the PATH, or $RTCHECK_GOROOT
    Java     a JDK, 21 or later          $RTCHECK_JAVA_HOME, $JAVA_HOME, or the system's
    Kotlin   that, and Kotlin 2.5        `kotlinc` on the PATH, or $RTCHECK_KOTLIN_HOME
    C        clang                       $RTCHECK_CLANG, or `clang` on the PATH

Without it the file's status is `language tool missing` and the detail says what to install: never silence, never `ok`.
The checked code is parsed only, never compiled to a program and never run. What is compiled, once, into the cache
folder, is the adapters' own small readers (gosrc/dump.go, jvm/TreeDump.java, jvm/KtDump.java).

Java and Kotlin files are read alone. A Go file is read with the other files of its package that are in its folder
(for an older version of the file too: they are as they are on disk now). A package that is not in Go's standard library
is not read, and a function that uses one is refused. In C the file's own folder is searched for its headers. Go and C refuse a function that
is outside their subset, whole and with the reason (`refused`); Java and Kotlin write an explicit unknown.
"""
import atexit
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from index import coretree as C
from shared import assume as A
from shared import demand

from . import info, source
from .pyadapter import SourceError, judge_words, plans_of

_WORK, _DUMPS, _READY = [], {}, {}


class ToolMissing(SourceError):
    status = "language tool missing"


class NotRead(SourceError):
    """The language's tool ran and gave no tree: an error in the file, or a header that was not found."""


def work():
    """A folder for this run's copies of the sources, removed at the end."""
    if not _WORK:
        _WORK.append(Path(tempfile.mkdtemp(prefix=info.NAME + "-src-")))
        atexit.register(shutil.rmtree, _WORK[0], True)
    return _WORK[0]


def home():
    """Where the adapters' compiled readers are kept: one folder for each build of this tool."""
    root = os.environ.get(info.ENV_CACHE) or os.path.join(source.cache_root(), info.NAME)
    return Path(root) / "readers" / info.build_info()["tool_hash"][:16]


def unpack(name):
    """One of the readers' sources as a file on disk (in a zipapp it is not one)."""
    p, data = home() / "src" / name, info.data("readers/" + name)
    if not p.exists() or p.read_bytes() != data:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}")
        tmp.write_bytes(data)
        os.replace(tmp, p)
    return p


def said(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (p.stdout or p.stderr).strip() if p.returncode == 0 else ""


def once(fn):
    """The set-up of a language, or its ToolMissing, remembered."""
    def go():
        if fn.__name__ not in _READY:
            try:
                _READY[fn.__name__] = fn()
            except ToolMissing as e:
                _READY[fn.__name__] = e
        got = _READY[fn.__name__]
        if isinstance(got, ToolMissing):
            raise got
        return got
    return go


@once
def go_tool():
    root = os.environ.get(info.ENV + "_GOROOT") or (said(["go", "env", "GOROOT"]) if shutil.which("go") else "")
    exe = Path(root) / "bin" / ("go.exe" if os.name == "nt" else "go")
    if not root or not exe.exists():
        raise ToolMissing(f"Go files need the Go toolchain: install it (go.dev/dl, or `brew install go`), or set {info.ENV}_GOROOT")
    from goport import godump
    godump.GOROOT, godump.GO = Path(root), exe
    unpack("gosrc/types.go")
    unpack("gosrc/facts.go")
    godump.HERE = unpack("gosrc/dump.go").parent.parent
    godump.SCRATCH, godump.CACHE = home() / "go", home().parent / "go"      # Go's own build cache: every version of this tool can use it
    godump.LOW = []
    godump.BIN = godump.SCRATCH / "bin" / hashlib.sha256(root.encode()).hexdigest()[:8]
    return godump


@once
def java_tool():
    places = [os.environ.get(info.ENV + "_JAVA_HOME"), os.environ.get("JAVA_HOME")]
    if os.path.exists("/usr/libexec/java_home"):
        places.append(said(["/usr/libexec/java_home", "-v", "21+"]))
    if shutil.which("javac"):
        places.append(str(Path(os.path.realpath(shutil.which("javac"))).parent.parent))
    seen = []
    for p in filter(None, places):
        m = re.search(r"javac (\d+)", said([os.path.join(p, "bin", "javac"), "-version"]))
        if m and int(m[1]) >= 21:
            break
        seen.append(f"{p} has {'Java ' + m[1] if m else 'no javac'}")
    else:
        raise ToolMissing(f"Java and Kotlin files need a JDK, version 21 or later: install one, or set {info.ENV}_JAVA_HOME" + (f" ({'; '.join(seen)})" if seen else ""))
    from javaport import jvm_run
    tmp = home() / "jvm" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    jvm_run.HERE = unpack("jvm/TreeDump.java").parent.parent
    jvm_run.SCRATCH, jvm_run.CLASSES = home() / "jvm", home() / "jvm" / f"classes-{m[1]}"
    jvm_run.FLAGS = [f"-Djava.io.tmpdir={tmp}" if f.startswith("-Djava.io.tmpdir=") else f for f in jvm_run.FLAGS]
    jvm_run.TMP, jvm_run.jdk21 = str(tmp), lambda: p
    jvm_run.LOW = []
    jvm_run.version = m[1]
    return jvm_run


@once
def kotlin_tool():
    jvm = java_tool()
    root = os.environ.get(info.ENV + "_KOTLIN_HOME")
    if not root and shutil.which("kotlinc"):
        root = Path(os.path.realpath(shutil.which("kotlinc"))).parent.parent
    lib = next((d for d in (Path(root) / "lib", Path(root) / "libexec" / "lib") if (d / "kotlin-compiler.jar").exists()), None) if root else None
    need = f"Kotlin files need the Kotlin 2.5 compiler: install it (`brew install kotlin`), or set {info.ENV}_KOTLIN_HOME"
    if lib is None:
        raise ToolMissing(need)
    f = lib.parent / "build.txt"
    version = f.read_text(encoding="utf-8").strip() if f.exists() else "unknown"
    if not version.startswith("2.5."):           # the reader uses the compiler's internal interface
        raise ToolMissing(f"{need} ({lib.parent} has version {version})")
    from javaport import ktdump
    ktdump.KOTLIN, ktdump.LIB = lib.parent, lib
    ktdump.JARS = [lib / j.name for j in ktdump.JARS]
    ktdump.SOURCE = unpack("jvm/KtDump.java")
    ktdump.CLASSES, ktdump.HOME = home() / "kt" / f"classes-{jvm.version}-{version}", home() / "kt" / "home"
    ktdump.TMP, ktdump.java_home = jvm.TMP, jvm.jdk21
    return ktdump


@once
def c_tool():
    exe = os.environ.get(info.ENV + "_CLANG") or shutil.which("clang")
    if not exe or not said([exe, "--version"]):
        raise ToolMissing(f"C files need clang: install it (on a Mac `xcode-select --install`), or set {info.ENV}_CLANG")
    from cport import cdump, rules
    rules.CLANG = cdump.CLANG = exe
    rules.TMP, rules.SCRATCH = work() / "tmp", work()
    return cdump


def on_disk(data, name):
    """This text as a file of its own, under its own name."""
    p = work() / hashlib.sha256(name.encode() + b"\0" + data).hexdigest()[:24] / os.path.basename(name)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.removeprefix(b"\xef\xbb\xbf"))
    return p


class Module:
    """One parsed file of a language: its functions with their identities, as pyadapter.Module has them."""

    def __init__(self, adapter, data, path):
        self.adapter, self.data, self.language = adapter, data, None
        self.functions, self.failed, self.refused, self.notes, self._text = [], [], {}, [], None
        lines = data.splitlines(keepends=True)
        try:
            data.decode("utf-8-sig")
            for name, tree, first, last, why in adapter.read(self, data, path):
                if tree is None:
                    self.failed.append(name)
                    self.refused[name] = why
                    continue
                self.functions.append({"qualname": name, "line": first, "end_line": last, "unit": True, "hash": C.core_hash(tree),
                                       "shape": C.shape_hash(tree), "nodes": C.nodes(tree), "anchor": C.anchor(lines, first, last),
                                       "feats": None, "def": None, "tree": tree})
        except UnicodeDecodeError:
            raise NotRead("not UTF-8") from None
        except RecursionError:
            raise NotRead("nested too deeply to be parsed or hashed on this platform") from None
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            raise NotRead(f"the {adapter.LANGUAGE} reader failed: {e}"[:600]) from None

    def text(self):
        if self._text is None:
            self._text = "utf-8", self.data.decode("utf-8-sig").splitlines(keepends=True)
        return self._text

    def find(self, name):
        exact = [d for d in self.functions if d["qualname"] == name]
        return exact or [d for d in self.functions if d["qualname"].split("(")[0].endswith("." + name)]


def unique(rows):
    """Overloads have one name in some adapters: the later ones get their line, so that a name means one function."""
    seen = set()
    for name, *rest in rows:
        if name in seen:
            name = f"{name}@{rest[1]}"
        seen.add(name)
        yield (name, *rest)


class Adapter:
    SourceError = SourceError

    def __init__(self, language, extensions, read, prepare=None):
        self.LANGUAGE, self.EXTENSIONS, self._read, self.prepare = language, extensions, read, prepare or (lambda items: None)

    def read(self, module, data, path):
        return unique(self._read(module, data, path))

    def Module(self, data, path=None):
        return Module(self, data, path or "input" + self.EXTENSIONS[0])

    def identity(self, d):
        return {"name": d["qualname"], "language": self.LANGUAGE, "line": d["line"], "end_line": d["end_line"], "unit": True,
                "anchor": d["anchor"].hex(), "hash": d["hash"].hex(), "shape": d["shape"].hex(), "nodes": d["nodes"]}

    def features(self, d):
        return C.features(d["tree"])

    def findings(self, module, d, antt=None, detail=False, context=None, tree=None):
        """As pyadapter.findings. The sites are the checker's own, in the order of the text."""
        run, planner, plans = plans_of(d, module.language, antt)
        _, lines = module.text()
        out = []
        for n, ((kind, at), r) in enumerate(sorted(plans.items(), key=lambda x: (x[0][1], x[0][0]))):
            line = at[0]
            site = {"n": n, "kind": "division" if kind == "divisor" else kind, "line": line, "col": max(at[1] - 1, 0),
                    "text": lines[line - 1].strip()[:200] if 0 < line <= len(lines) else ""}
            site.update(judge_words(r, antt, planner, detail))
            out.append(site)
        large = bool(getattr(run, "too_large", False))
        if large and not out:
            status, reason = demand.missing(run)
            out.append({"n": 0, "kind": "function", "line": d["line"], "col": 0, "text": "", "status": status, "grade": None, "guessed": False,
                        "moved_to_caller": False, "local": {"status": status, "reason": reason, "assumptions": [], "grade": None}})
        return {"sites": out, "too_large": large, "other_checker_sites": 0}


# ---------------------------------------------------------------- Go

def read_go(m, data, path):
    godump = go_tool()
    from goport import golower, rules
    here = Path(path)
    others = sorted(p for p in here.parent.glob("*.go") if p.name != here.name and (here.name.endswith("_test.go") or not p.name.endswith("_test.go"))) if here.exists() else []
    dump = godump.dump_in(on_disk(data, path), [p.absolute() for p in others])
    if not dump.get("funcs") and dump.get("errors"):
        raise NotRead(f"not parsed as Go: {dump['errors'][0]}"[:400])
    m.language = rules.language(dump["header"])
    m.notes = [f"not understood: {x[len(str(here.parent)) + 1:] if x.startswith(str(here.parent)) else os.path.basename(x)}" for x in dump["stray"]]
    m.notes += [f"{fn['name']} is trusted: {fn['trust']}" for fn in dump["funcs"] if fn["trust"]]
    for name, fn, tree, why in golower.functions(dump, crashes=True):
        if fn["body"]:
            yield name.removeprefix("main."), tree, fn["line"], fn["end"], "; ".join(sorted(why))


# ---------------------------------------------------------------- Java and Kotlin: one JVM for many files

def batch(lang, items, dump):
    """Parse many files with one JVM ahead of time. items: [(bytes, path)]."""
    todo = {str(on_disk(d, p)): (lang, d, os.path.basename(p)) for d, p in items if (lang, d, os.path.basename(p)) not in _DUMPS}
    paths = list(todo)
    for i in range(0, len(paths), 150):
        part = paths[i:i + 150]
        _, recs = dump(part)
        for p, r in zip(part, recs):
            _DUMPS[todo[p]] = r


def dumped(lang, data, path, dump):
    key = (lang, data, os.path.basename(path))
    if key not in _DUMPS:
        batch(lang, [(data, path)], dump)
    r = _DUMPS.get(key)
    if r is None or r.get("tree") is None or not r.get("ok", True):
        raise NotRead(f"not parsed as {lang.capitalize()}: {str(((r or {}).get('errors') or [(r or {}).get('error') or 'no answer'])[0])[:300]}")
    return r["tree"]


def quiet(prepare):
    """Reading ahead only saves time: what goes wrong in it is found again, and reported, file by file."""
    def go(items):
        try:
            prepare(items)
        except (SourceError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass
    return go


def java_dump(paths):
    return java_tool().dump_java(paths)


def read_java(m, data, path):
    java_tool()
    from javaport import rules
    from javaport.jlower import functions
    m.language = rules.language("java", "21")
    for name, node, tree, _ in functions(dumped("java", data, path, java_dump), syntax=True):
        yield name, tree, node["@"][0], node["@"][-1], None


def kotlin_dump(paths):
    return kotlin_tool().dump(paths)


def read_kotlin(m, data, path):
    kotlin_tool()
    from javaport import rules
    from javaport.klower import kotlin_functions
    m.language = rules.language("kotlin", "2.5")
    for name, tree, _ in kotlin_functions(dumped("kotlin", data, path, kotlin_dump)):
        yield name, tree, tree.at[0], tree.at[-1], None


# ---------------------------------------------------------------- C

def read_c(m, data, path):
    cdump = c_tool()
    from cport import clower, rules
    p = on_disk(data, path)
    folder = os.path.dirname(os.path.abspath(path))
    try:
        unit = cdump.Unit(p, ("-iquote", folder, "-I", folder), out=p.with_suffix(".ast.json"))
    except cdump.ParseError as e:
        raise NotRead(f"clang does not accept the file alone: {str(e).replace(str(p.parent) + os.sep, '')}") from None
    except (cdump.TooBig, json.JSONDecodeError) as e:
        raise NotRead(f"clang's tree of the file was not read: {e}") from None
    finally:
        p.with_suffix(".ast.json").unlink(missing_ok=True)
    m.language = rules.language()
    for name, node, tree, why in clower.functions(unit):
        r = node["range"]
        yield name, tree, r["begin"].get("expansionLoc", r["begin"])["line"], r["end"].get("expansionLoc", r["end"])["line"], ": ".join(filter(None, why or ()))


GO = Adapter("go", (".go",), read_go)
ADAPTERS = (GO,
            Adapter("java", (".java",), read_java, quiet(lambda items: batch("java", items, java_dump))),
            Adapter("kotlin", (".kt", ".kts"), read_kotlin, quiet(lambda items: batch("kotlin", items, kotlin_dump))),
            Adapter("c", (".c",), read_c))
