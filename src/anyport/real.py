"""Each language's own compiler or interpreter against the lowered trees (meaning.py).

    python3 anyport/real.py [LANGUAGE...]

For each language: its two example files, and probes of every operator written here, called with many arguments: small, negative and at
the ends of the language's numbers. An input on which the tree has an open obligation is left out: there nothing is promised.
A language whose tool is not found is said to be NOT RUN; LANG_TOOLS names a folder where more tools are looked for.
"""
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from anyport import check, lower, meaning                        # noqa: E402
from anyport.profiles import ALL, BY                             # noqa: E402

LANG = ROOT.parent / "lang"
TOOLS = Path(os.environ.get("LANG_TOOLS", "/nowhere"))


def tool(*names):
    for n in names:
        for p in [*TOOLS.glob(n), *TOOLS.glob(f"*/{n}"), *TOOLS.glob(f"*/bin/{n}"), *TOOLS.glob(f"*/src/{n}"), *TOOLS.glob(f"*/*/bin/{n}"), *TOOLS.glob(f"*/*/*/bin/{n}"), *TOOLS.glob(f"*/*/*/*/bin/{n}")]:
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
        if p := shutil.which(n):
            return p
    raise FileNotFoundError(names[0])


# ---------------------------------------------------------------- the probes

OPS = {"add": "a + b", "sub": "a - b", "mul": "a * b", "quot": "a / b", "rest": "a % b", "neg": "-a", "chain": "a - b - 1", "mixed": "a + b * 2 - a % 7",
       "least": "min(a, b)", "size": "abs(a)", "left": "a << b", "right": "a >> b", "loop": None}


def probes(p):
    """The text of a file with one function per operator that the language has."""
    n, c = p.name, p.comment
    say = f"{c} rattle: (a: int, b: int) -> int\n"
    ex = {k: v for k, v in OPS.items() if v}
    if n in ("javascript", "typescript"):
        ex |= {"quot": "Math.trunc(a / b)", "floor": "Math.floor(a / b)", "least": "Math.min(a, b)", "size": "Math.abs(a)"}
        del ex["left"], ex["right"]
    elif n in ("c", "cpp", "objc"):
        del ex["least"], ex["left"]
        ex["size"] = "a < 0 ? -a : a"
    elif n in ("java", "scala"):
        ex |= {"least": "Math.min(a, b)", "size": "Math.abs(a)", "floor": "Math.floorMod(a, b)"}
    elif n == "csharp":
        ex |= {"least": "Math.Min(a, b)", "size": "Math.Abs(a)"}
    elif n == "kotlin":
        ex |= {"least": "minOf(a, b)", "size": "if (a < 0) -a else a", "floor": "a.mod(b)", "flor": "a.floorDiv(b)"}
        del ex["left"], ex["right"]
    elif n in ("python", "lua"):
        ex["quot"] = "a // b"
        if n == "lua":
            ex |= {"least": "math.min(a, b)", "size": "math.abs(a)"}
            del ex["left"], ex["right"]                          # its >> brings in zeros
        else:
            del ex["left"], ex["right"]
    elif n == "ruby":
        del ex["left"], ex["right"]
        ex |= {"least": "a < b ? a : b", "size": "a.abs"}
    elif n == "php":
        ex["quot"] = "intdiv(a, b)"
    elif n == "go":
        ex["size"] = None
    elif n == "swift":
        del ex["left"], ex["right"]
    elif n == "rust":
        ex |= {"least": "a.min(b)", "size": "a.abs()", "floor": "a.rem_euclid(b)"}
        del ex["left"], ex["floor"]
    elif n == "dart":
        ex |= {"quot": "a ~/ b", "size": "a.abs()", "least": "a < b ? a : b"}
        del ex["left"], ex["right"]
    elif n == "r":
        ex |= {"quot": "a %/% b", "rest": "a %% b", "mixed": "a + b * 2L - a %% 7L", "chain": "a - b - 1L"}
        del ex["left"], ex["right"]
    elif n == "shell":
        ex = {k: v for k, v in ex.items() if k not in ("least", "size", "left", "right")}
    elif n == "powershell":
        ex |= {"quot": "[math]::Truncate(a / b)", "floor": "[math]::Floor(a / b)", "least": "[math]::Min(a, b)", "size": "[math]::Abs(a)"}
        del ex["left"], ex["right"]
    elif n == "sql":
        ex |= {"neg": "0 - a", "least": "least(a, b)", "remn": "mod(a, b)"}
        del ex["left"], ex["right"]
    elif n == "matlab":
        ex |= {"quot": "fix(a / b)", "floor": "floor(a / b)", "rest": "mod(a, b)", "remn": "rem(a, b)", "mixed": "a + b * 2 - mod(a, 7)"}
        del ex["left"], ex["right"]
    elif n == "perl":
        ex |= {"quot": "int(a / b)", "least": "a < b ? a : b"}
        del ex["left"], ex["right"]
    elif n == "fortran":
        ex |= {"rest": "mod(a, b)", "floor": "modulo(a, b)", "mixed": "a + b * 2 - mod(a, 7)"}
        del ex["left"], ex["right"]
    elif n == "pascal":
        ex |= {"quot": "a div b", "rest": "a mod b", "mixed": "a + b * 2 - a mod 7"}
        del ex["left"], ex["right"], ex["least"], ex["size"]
    ex = {k: v for k, v in ex.items() if v}
    var = lambda e: re.sub(r"\b([ab])\b(?!\()", r"$\1", e)
    one = {
        "javascript": "function {f}(a, b) {{ return {e}; }}", "typescript": "export function {f}(a: number, b: number): number {{ return {e}; }}",
        "python": "def {f}(a, b):\n    return {e}\n", "java": "static int {f}(int a, int b) {{ return {e}; }}", "php": "function {f}_(int $a, int $b): int {{ return {e}; }}",
        "csharp": "public static int {f}(int a, int b) {{ return {e}; }}", "cpp": "int {f}_(int a, int b) {{ return {e}; }}", "c": "int {f}_(int a, int b) {{ return {e}; }}",
        "objc": "int {f}_(int a, int b) {{ return {e}; }}", "ruby": "def {f}_(a, b)\n  {e}\nend", "swift": "func {f}(_ a: Int, _ b: Int) -> Int {{\n  return {e}\n}}",
        "go": "func {f}(a, b int) int {{\n\treturn {e}\n}}", "r": "{f}_ <- function(a, b) {{\n  {e}\n}}", "shell": "{f}_() {{\n  local a=$1 b=$2\n  echo $(( {e} ))\n}}",
        "kotlin": "fun {f}(a: Int, b: Int): Int = {e}", "scala": "def {f}(a: Int, b: Int): Int = {{ {e} }}", "powershell": "function Get-P{f}([int]$a, [int]$b) {{\n    return {e}\n}}",
        "dart": "int {f}(int a, int b) {{ return {e}; }}", "rust": "fn {f}(a: i64, b: i64) -> i64 {{ {e} }}",
        "sql": "create function {f}_(a int, b int) returns int language sql immutable\nreturn {e};", "matlab": "function r = {f}_(a, b)\n  r = {e};\nend",
        "perl": "sub {f}_ {{\n    my ($a, $b) = @_;\n    return {e};\n}}", "lua": "function M.{f}(a, b)\n  return {e}\nend",
        "fortran": "integer function {f}_(a, b)\n  integer, intent(in) :: a, b\n  {f}_ = {e}\nend function", "pascal": "function {f}_(a, b: Integer): Integer;\nbegin\n  Result := {e};\nend;",
    }[n]
    text = "\n\n".join(say + one.format(f=k, e=var(v) if n in ("php", "perl", "powershell") else v) for k, v in ex.items())
    names = [f"{k}_" for k in ex]
    head, foot = {"php": ("<?php\n", ""), "java": ("final class Probe {\n", "\n}\n"), "csharp": ("using System;\npublic static class Probe {\n", "\n}\n"), "go": ("package examples\n\n", "\n"),
                  "scala": ("object Probe {\n", "\n}\n"), "lua": ("local M = {}\n\n", "\n\nreturn M\n"), "matlab": ("1;\n\n", "\n"), "fortran": ("module probe\n  implicit none\ncontains\n\n", "\nend module\n"),
                  "objc": ("#import <Foundation/Foundation.h>\n\n", "\n"),
                  "pascal": ("unit probe;\n\n{$mode objfpc}\n\ninterface\n\n" + "\n".join(f"function {x}(a, b: Integer): Integer;" for x in names) + "\n\nimplementation\n\n", "\n\nend.\n")}.get(n, ("", "\n"))
    return head + text + foot


# ---------------------------------------------------------------- the calls, as each language writes them

def number(p, v):
    if p.name == "r":
        return f"{v}L" if v >= 0 else f"(-{-v}L)"
    if p.name == "sql" and v == -2 ** 31:
        return "(-2147483647 - 1)"
    if v == -2 ** 31 and p.name in ("c", "cpp", "objc", "fortran", "csharp"):
        return "(-2147483647 - 1)"
    if v == -2 ** 63 and p.name in ("php", "lua", "go", "swift", "rust", "dart"):
        return "(-9223372036854775807 - 1)"
    return str(v) if v >= 0 or p.name in ("shell", "powershell") else f"({v})"


def items(p, xs):
    s = ", ".join(number(p, x) for x in xs)
    return {"javascript": f"[{s}]", "typescript": f"[{s}]", "python": f"[{s}]", "java": f"new int[]{{{s}}}", "php": f"[{s}]", "csharp": f"new int[]{{{s}}}", "cpp": f"std::vector<int>{{{s}}}",
            "c": f"(int[]){{{s or 0}}}", "objc": f"(int[]){{{s or 0}}}", "ruby": f"[{s}]", "swift": f"[{s}]", "go": f"[]int{{{s}}}", "r": f"c({s})" if xs else "integer(0)", "shell": " ".join(map(str, xs)),
            "kotlin": f"intArrayOf({s})", "scala": f"Array[Int]({s})", "powershell": f"([int[]]@({s}))", "dart": f"<int>[{s}]", "rust": f"&[{s}]", "sql": f"array[{s}]::int[]", "matlab": f"[{s}]", "perl": f"[{s}]",
            "lua": f"{{{s}}}", "fortran": f"[integer :: {s}]", "pascal": f"[{s}]"}[p.name]


def program(p, stem, text, calls, d):
    """Writes the files; the command that prints one answer per line is the result."""
    n = p.name
    args = [(f, [items(p, a) if isinstance(a, list) else number(p, a) for a in xs]) for f, xs in calls]
    dot = lambda form, sep=", ": "\n".join(form.format(f=f, a=sep.join(a)) for f, a in args)

    def put(name, s):
        (d / name).write_text(s, encoding="utf-8")
        return str(d / name)
    text = re.sub(r"(?m)^(1;|if \(typeof module.*|return M)\s*$", "", text) if n in ("javascript", "perl") else text
    sh = lambda *c: ["bash", "-c", " && ".join(c)]
    if n == "javascript":
        return [tool("node"), put("t.js", text + "\n" + dot("console.log(String({f}({a})));"))]
    if n == "typescript":
        return [tool("bun", "node"), put("t.ts", text + "\n" + dot("console.log(String({f}({a})));"))]
    if n == "python":
        return [sys.executable, "-I", put("t.py", text + "\n" + dot("print({f}({a}))"))]
    if n == "php":
        return [tool("php"), "-d", "memory_limit=1G", put("t.php", text + "\n" + dot('echo {f}({a}), "\\n";'))]
    if n == "ruby":
        return [tool("ruby"), put("t.rb", text + "\n" + dot("puts {f}({a})"))]
    if n == "perl":
        return [tool("perl"), put("t.pl", text + "\nmy ($a1) = (0);\n" + dot('printf("%d\\n", {f}({a}));'))]
    if n == "r":
        return [tool("Rscript"), put("t.R", text + "\n" + dot("cat(format({f}({a}), scientific = FALSE), sep = '\\n')"))]
    if n == "shell":
        return [tool("bash"), put("t.sh", text + "\n" + dot("{f} {a}", " "))]
    if n == "powershell":
        return [tool("pwsh"), "-NoProfile", "-File", put("t.ps1", text + "\n" + dot("Write-Output ([long]({f} {a}))", " "))]
    if n == "lua":
        put("m.lua", text)
        return [tool("lua", "lua5.4"), put("t.lua", f"local M = dofile({str(d / 'm.lua')!r})\n" + dot("print(M.{f}({a}))"))]
    if n == "matlab":
        o = tool("octave-cli", "octave")
        return ["env", f"PATH={Path(o).parent}:{os.environ['PATH']}", f"OCTAVE_HOME={Path(o).parent.parent}", o, "--norc", "--quiet", put("t.m", text + "\n" + dot('printf("%.0f\\n", {f}({a}));'))]
    if n == "swift":
        return sh(f"{tool('swiftc')} -Onone -o {d}/t {put('main.swift', text + chr(10) + dot('print({f}({a}))'))}", f"{d}/t")
    if n == "rust":
        return sh(f"{tool('rustc')} -A warnings -C debug-assertions=on -o {d}/t {put('t.rs', text + chr(10) + 'fn main() {' + chr(10) + dot('println!(chr, {f}({a}));').replace('chr', chr(34) + '{}' + chr(34)) + chr(10) + '}')}", f"{d}/t")
    if n == "objc" and sys.platform != "darwin":
        raise FileNotFoundError("Foundation (a Mac)")
    if n in ("c", "cpp", "objc"):
        ext, cc = {"c": ("c", "cc"), "cpp": ("cpp", "c++ -std=c++17"), "objc": ("m", "clang")}[n]
        cc = tool(cc.split()[0]) + "".join(" " + x for x in cc.split()[1:])
        src = put(f"t.{ext}", "#include <stdio.h>\n#include <stdlib.h>\n" + text + "\nint main(void) {\n" + dot('printf("%d\\n", {f}({a}));') + "\nreturn 0;\n}\n")
        return sh(f"{cc} -w -O0 -fsanitize=undefined -fno-sanitize-recover=undefined -o {d}/t {src}" + (" -framework Foundation" if n == "objc" and sys.platform == "darwin" else ""), f"{d}/t")
    if n == "go":
        put("go.mod", "module t\n\ngo 1.21\n")
        put("a.go", re.sub(r"(?m)^package \w+", "package main", text))
        put("main.go", 'package main\n\nimport "fmt"\n\nfunc main() {\n' + dot("fmt.Println({f}({a}))") + "\n}\n")
        go = Path(os.environ["RTCHECK_GOROOT"]) / "bin" / "go" if os.environ.get("RTCHECK_GOROOT") else tool("go")
        return sh(f"cd {d}", f"{go} run .")
    if n == "java":
        put(f"{stem}.java", text)
        many = [args[i:i + 200] for i in range(0, len(args), 200)]
        body = "".join(f"static void p{i}() {{\n" + "\n".join(f"System.out.println({stem}.{f}({', '.join(a)}));" for f, a in part) + "\n}\n" for i, part in enumerate(many))
        put("Main.java", "public class Main {\n" + body + "public static void main(String[] x) { " + " ".join(f"p{i}();" for i in range(len(many))) + " }\n}\n")
        return sh(f"cd {d}", f"{tool('javac')} *.java", f"{tool('java')} -cp . Main")
    if n == "csharp":
        put("A.cs", text)
        put("Main.cs", f"static class M {{ static void Main() {{\n" + "\n".join(f"System.Console.WriteLine({stem}.{f}({', '.join(a)}));" for f, a in args) + "\n} }\n")
        v = subprocess.run([tool("dotnet"), "--version"], capture_output=True, text=True).stdout.split(".")[0]
        put("t.csproj", f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net{v}.0</TargetFramework><NoWarn>$(NoWarn);CS0220</NoWarn></PropertyGroup></Project>')
        return sh(f"cd {d}", "export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1", f"{tool('dotnet')} run -v q")
    if n == "kotlin":
        home = os.environ.get("RTCHECK_KOTLIN_HOME")
        kc = f"{home}/bin/kotlinc" if home else tool("kotlinc")
        src = put("t.kt", text + "\nfun main() {\n" + dot("println({f}({a}))") + "\n}\n")
        return sh(f"{kc} -nowarn {src} -include-runtime -d {d}/t.jar", f"{tool('java')} -jar {d}/t.jar")
    if n == "scala":
        src = put("t.scala", text + "\nobject Main {\n  def main(x: Array[String]): Unit = {\n" + "\n".join(f"println({stem}.{f}({', '.join(a)}))" for f, a in args) + "\n}\n}\n")
        return sh(f"mkdir -p {d}/o", f"{tool('scalac')} -nowarn -d {d}/o {src}", f"{tool('scala')} run -cp {d}/o -M Main --server=false" if False else f"{tool('java')} -cp {d}/o:{scala_library()} Main")
    if n == "dart":
        return [tool("dart"), "--disable-analytics", "run", put("t.dart", text + "\nvoid main() {\n" + dot("print({f}({a}));") + "\n}\n")]
    if n == "fortran":
        src = put("t.f90", text + f"\nprogram main\n  use {stem}\n  implicit none\n" + dot("print '(I0)', {f}({a})") + "\nend program\n")
        return sh(f"cd {d}", f"{tool('gfortran')} -w -fno-range-check -ffree-line-length-none -o t {src}", "./t")
    if n == "pascal":
        put(f"{stem}.pas", text.replace("implementation\n", "implementation\n\nuses Math;\n", 1) if "Min(" in text else text)
        src = put("main.pas", f"program main;\n{{$mode objfpc}}\nuses {stem};\nbegin\n" + dot("writeln({f}({a}));") + "\nend.\n")
        fpc = Path(tool("fpc"))
        units = "".join(f" -Fu{u}/*" for u in fpc.resolve().parent.parent.glob("lib/fpc/*/units/*"))
        sdk = " -XR/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk" if sys.platform == "darwin" else ""
        return sh(f"cd {d}", f"export PATH={fpc.parent}:$PATH", f"({fpc} -v0ew -Mobjfpc{units}{sdk} {src} > fpc.log || (cat fpc.log; false))", "./main")
    if n == "sql":
        url = os.environ.get("LANG_PG")
        if not url:
            raise FileNotFoundError("LANG_PG (a PostgreSQL that may be written to)")
        src = put("t.sql", "begin;\nset local client_min_messages = error;\ncreate schema t_rattle; set local search_path = t_rattle, pg_catalog;\n" + text + "\n" + dot("select t_rattle.{f}({a});") + "\nrollback;\n")
        return [tool("psql"), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-f", src, url]
    raise NotImplementedError(n)


def scala_library():
    home = Path(tool("scalac")).resolve().parent.parent
    return ":".join(str(x) for x in home.rglob("*.jar") if re.search(r"/(scala3?-library)[^/]*\.jar$", str(x)))


# ---------------------------------------------------------------- inputs

def value(p, t, rnd):
    if t[0] == "opt":
        t = t[1]
    if t[0] == "list":
        return [value(p, t[1], rnd) for _ in range(rnd.choice((0, 1, 1, 2, 3, 5)))]
    if t[0] == "must":
        lo = max([c + (op == "gt") for op, c in t[2] if op in ("ge", "gt")], default=-10 ** 6)
        hi = min([c - (op == "lt") for op, c in t[2] if op in ("le", "lt")], default=10 ** 6)
        return rnd.choice((lo, hi, rnd.randint(lo, hi), rnd.randint(lo, min(hi, lo + 10))))
    bits = t[1] or p.int[1] or 70
    if p.name == "scala" or p.name == "java":
        bits = 32
    lo, hi = -(1 << bits - 1), (1 << bits - 1) - 1
    if bits in (53, 54):
        hi = 2 ** (bits - 1) - 1
        lo = -hi
    if p.name == "r":
        lo += 1
    return rnd.choice((0, 1, -1, 2, -2, 7, -7, 3, 33, lo, hi, lo + 1, hi - 1, rnd.randint(-100, 100), rnd.randint(-100, 100), rnd.randint(-40000, 40000), rnd.randint(lo, hi)))


def one(p, path, text, seed, many):
    """(answers compared, wrong ones as text)"""
    c = check.Checked(p, [(path, text.encode())], check.Project(), lambda u, tree: {"too_large": False, "sites": []})
    out, facts = c.run()
    trees = {u.name: u.tree for u in c.units if u.tree is not None}
    bad = [f"{Path(path).name}:{line}: not lowered: {what}" for _, line, _, what in out if "does not read" in what or "not understood" in what or "known here" in what or "its line" in what]
    if len(trees) < len(c.units) or not trees:
        return 0, bad or ["nothing was lowered"]
    rnd, calls, want = random.Random(seed), [], []
    for f in c.files:
        for g in f.functions:
            if g.sig is None:
                continue
            for _ in range(many):
                xs = [value(p, t, rnd) for _, t in g.sig.params]
                names = [q for q, _ in g.sig.params]
                for q, size in g.sig.sizes.items():
                    xs[names.index(size)] = len(xs[names.index(q)])
                try:
                    v = meaning.Run(trees).call(c.unit(f, g), [list(x) if isinstance(x, list) else x for x in xs])
                except meaning.Fault:
                    continue
                calls.append((g.name, xs))
                want.append(v)
    if len({f for f, _ in calls}) < len(trees):
        bad += [f"no input of {set(t.split('@')[0] for t in trees) - {f for f, _ in calls}} was without a fault"]
    with tempfile.TemporaryDirectory() as d:
        cmd = program(p, Path(path).stem, text, calls, Path(d))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        got = r.stdout.replace("\u2212", "-").split()         # some locales write a minus of their own
    if r.returncode or len(got) != len(want):
        return 0, bad + [f"{Path(path).name}: status {r.returncode}, {len(got)} answers of {len(want)}: {(r.stderr or r.stdout)[-600:]}"]
    wrong = [f"{Path(path).name}: {f}({', '.join(map(str, xs))}) is {g}, and the tree says {w}" for (f, xs), w, g in zip(calls, want, got) if str(w) != re.sub(r"^-0$", "0", re.sub(r"\.0$", "", g))]
    return len(want), bad + wrong[:5] + [f"... {len(wrong)} wrong"] * bool(wrong)


def language(p, seed=1, many=40):
    files = [(str(f), f.read_text(encoding="utf-8")) for f in sorted((LANG / p.name / "examples").glob("*.*")) if check.language_of(str(f), f.read_bytes()) is p and f.stem.lower() in ("fares", "stock")]
    stem = "Probe" if p.name in ("java", "csharp", "scala") else "probe"
    files.append((str(LANG / p.name / "examples" / f"{stem}{p.ext[0]}"), probes(p)))
    total, bad = 0, []
    for path, text in files:
        try:
            n, b = one(p, path, text, seed, many)
        except FileNotFoundError as e:
            return None, [f"no {e}"]
        total += n
        bad += b
    return total, bad


def main(argv):
    every = "--all" in argv                                    # a language that is NOT RUN fails too, but for one that only a Mac can run
    ps = [BY[a] for a in argv if a != "--all"] or ALL
    failed = 0
    with ThreadPoolExecutor(3) as pool:
        for p, (n, bad) in zip(ps, pool.map(language, ps)):
            failed += bool(bad) and (n is not None or every and not (p.name == "objc" and sys.platform != "darwin"))
            print(f"{'NOT RUN' if n is None else 'FAIL   ' if bad else 'ok     '} {p.title}: " + (f"{n} answers are the language's own" if not bad else "") + "\n   ".join(bad), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
