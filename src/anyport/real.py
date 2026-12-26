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


C_SWITCH = "{{\n  int k = a % 6, r = 7;\n  switch (k) {{\n    case 1: r = 10; break;\n    case 2: case 3: r = b; break;\n    case -1: return 4;\n    default: r = 0; break;\n  }}\n  return r;\n}}"
C_SWITCH = C_SWITCH.replace("{{", "{").replace("}}", "}")
# One function per language that chooses by the value of a number (cases.py): two values for a branch, a negative one, a range where there are any
CHOICE = {
    "c": "int pick_(int a, int b) " + C_SWITCH, "cpp": "int pick_(int a, int b) " + C_SWITCH, "objc": "int pick_(int a, int b) " + C_SWITCH,
    "java": "static int pick(int a, int b) " + C_SWITCH + "\n\n// rattle: (a: int, b: int) -> int\nstatic int choose(int a, int b) { return switch (a % 6) { case 1 -> 10; case 2, 3 -> b; case -1 -> 4; default -> 0; }; }",
    "csharp": "public static int pick(int a, int b) " + C_SWITCH + "\n\n// rattle: (a: int, b: int) -> int\npublic static int choose(int a, int b) { return (a % 6) switch { 1 => 10, 2 or 3 => b, -1 => 4, _ => 0 }; }",
    "dart": "int pick(int a, int b) " + C_SWITCH.replace("a % 6", "a.remainder(6)").replace("int k = a.remainder(6), r = 7;", "int k = a > 5 ? 2 : a;\n  int r = 7;"),
    "javascript": "function pick(a, b) " + C_SWITCH.replace("int k", "let k"), "typescript": "export function pick(a: number, b: number): number " + C_SWITCH.replace("int k", "let k"),
    "php": "function pick_(int $a, int $b): int {\n  $r = 7;\n  switch ($a % 6) {\n    case 1: $r = 10; break;\n    case 2: case 3: $r = $b; break;\n    case -1: return 4;\n    default: $r = 0;\n  }\n  return $r;\n}"
           "\n\n// rattle: (a: int, b: int) -> int\nfunction choose_(int $a, int $b): int { return match ($a % 6) { 1 => 10, 2, 3 => $b, -1 => 4, default => 0 }; }",
    "python": "def pick(a, b):\n    r = 7\n    match a % 6:\n        case 1:\n            r = 10\n        case 2 | 3:\n            r = b\n        case 5:\n            return 4\n        case _:\n            r = 0\n    return r",
    "ruby": "def pick_(a, b)\n  case a % 6\n  when 1 then 10\n  when 2..3 then b\n  when 4...5 then 4\n  else 0\n  end\nend",
    "swift": "func pick(_ a: Int, _ b: Int) -> Int {\n  var r = 7\n  switch a % 6 {\n  case 1: r = 10\n  case 2...3: r = b\n  case -1, 5: return 4\n  default: r = 0\n  }\n  return r\n}",
    "go": "func pick(a, b int) int {\n\tr := 7\n\tswitch a % 6 {\n\tcase 1:\n\t\tr = 10\n\tdefault:\n\t\tr = 0\n\tcase 2, 3:\n\t\tr = b\n\tcase -1:\n\t\treturn 4\n\t}\n\treturn r\n}"
          "\n\n// rattle: (a: int, b: int) -> int\nfunc tests(a, b int) int {\n\tswitch {\n\tcase a > b, a == 3:\n\t\treturn 1\n\tcase a > 0:\n\t\treturn 2\n\t}\n\treturn 3\n}",
    "kotlin": "fun pick(a: Int, b: Int): Int = when (a % 6) {\n    in 2..3 -> b\n    1 -> { 10 }\n    -1, 5 -> 4\n    else -> 0\n}\n\n// rattle: (a: int, b: int) -> int\n"
              "fun tests(a: Int, b: Int): Int {\n    when {\n        a > b -> return 1\n        a > 0 -> return 2\n        else -> return 3\n    }\n}",
    "scala": "def pick(a: Int, b: Int): Int = a % 6 match {\n  case 1 => 10\n  case 2 | 3 => b\n  case -1 => 4\n  case _ => 0\n}",
    "powershell": "function Get-Ppick([int]$a, [int]$b) {\n    switch ($a % 6) {\n        1 { return 10 }\n        2 { return $b }\n        -1 { return 4 }\n        default { return 0 }\n    }\n}",
    "rust": "fn pick(a: i64, b: i64) -> i64 {\n    match a % 6 {\n        1 => 10,\n        2..=3 => b,\n        -1 | 5 => 4,\n        _ => 0,\n    }\n}",
    "zig": "pub fn pick(a: i64, b: i64) i64 {\n    return switch (a) {\n        1 => 10,\n        2...9 => b,\n        -1, 15 => 4,\n        else => 0,\n    };\n}",
    "fortran": "integer function pick_(a, b)\n  integer, intent(in) :: a, b\n  integer :: k\n  k = mod(a, 6)\n  select case (k)\n  case (1)\n    pick_ = 10\n  case (2:3)\n    pick_ = b\n  case (-1, 5)\n    pick_ = 4\n  case default\n    pick_ = 0\n  end select\nend function",
    "pascal": "function pick_(a, b: Integer): Integer;\nbegin\n  case a mod 6 of\n    1: Result := 10;\n    2..3: Result := b;\n    -1, 5: Result := 4;\n  else\n    Result := 0;\n  end;\nend;",
    "ada": "function P_pick (A, B : Integer) return Integer is\nbegin\n   case A rem 6 is\n      when 1 => return 10;\n      when 2 .. 3 => return B;\n      when -1 | 5 => return 4;\n      when others => return 0;\n   end case;\nend P_pick;",
    "matlab": "function r = pick_(a, b)\n  k = rem(a, 6);\n  switch k\n    case 1\n      r = 10;\n    case {2, 3}\n      r = b;\n    otherwise\n      r = 0;\n  end\nend",
    "cobol": "       IDENTIFICATION DIVISION.\n       PROGRAM-ID. P-PICK.\n       DATA DIVISION.\n       WORKING-STORAGE SECTION.\n       01 K PIC S9(9) COMP-5.\n       LINKAGE SECTION.\n"
             "       01 A PIC S9(9) COMP-5.\n       01 B PIC S9(9) COMP-5.\n       01 R PIC S9(9) COMP-5.\n       PROCEDURE DIVISION USING A B R.\n           COMPUTE K = FUNCTION REM(A, 6).\n"
             "           EVALUATE K\n              WHEN 1\n                 MOVE 10 TO R\n              WHEN 2 THRU 3\n                 MOVE B TO R\n              WHEN -1\n              WHEN 5\n"
             "                 MOVE 4 TO R\n              WHEN OTHER\n                 MOVE 0 TO R\n           END-EVALUATE.\n       END PROGRAM P-PICK.",
}


# One that asks a map: a key that is tested first, one with something said instead, and how many there are
LOOKS = {
    "python": "def look(m, a):\n    if \"a\" in m and a > 0:\n        return m[\"a\"]\n    return m.get(\"b\", 7) if a != 0 else len(m)",
    "javascript": "function look(m, a) {\n  if (m.has(\"a\") && a > 0) { return m.get(\"a\"); }\n  if (a === 0) { return m.size; }\n  return m.get(\"b\") ?? 7;\n}",
    "typescript": "export function look(m: Map<string, number>, a: number): number {\n  if (m.has(\"a\") && a > 0) { return m.get(\"a\")!; }\n  if (a === 0) { return m.size; }\n  return m.get(\"b\") ?? 7;\n}",
    "java": "static int look(java.util.Map<String, Integer> m, int a) {\n  if (m.containsKey(\"a\") && a > 0) { return m.get(\"a\"); }\n  if (a == 0) { return m.size(); }\n  return m.getOrDefault(\"b\", 7);\n}",
    "csharp": "public static int look(System.Collections.Generic.Dictionary<string, int> m, int a) {\n  if (m.ContainsKey(\"a\") && a > 0) { return m[\"a\"]; }\n  if (a == 0) { return m.Count; }\n"
              "  return m.GetValueOrDefault(\"b\", 7);\n}",
    "kotlin": "fun look(m: Map<String, Int>, a: Int): Int {\n    if (\"a\" in m && a > 0) { return m.getValue(\"a\") }\n    if (a == 0) { return m.size }\n    if (m[\"c\"] != null) { return m[\"c\"]!! }\n    return m[\"b\"] ?: 7\n}",
    "go": "func look(m map[string]int, a int) int {\n\tif a == 0 {\n\t\treturn len(m)\n\t}\n\treturn m[\"a\"]\n}",
    "ruby": "def look_(m, a)\n  return m[\"a\"] if m.key?(\"a\") && a > 0\n  return m.size if a == 0\n  m.fetch(\"b\", 7)\nend",
    "php": "function look_(array $m, int $a): int {\n  if (isset($m[\"a\"]) && $a > 0) { return $m[\"a\"]; }\n  if ($a == 0) { return count($m); }\n  return $m[\"b\"] ?? 7;\n}",
    "swift": "func look(_ m: [String: Int], _ a: Int) -> Int {\n  if m[\"a\"] != nil && a > 0 { return m[\"a\"]! }\n  if a == 0 { return m.count }\n  return m[\"b\"] ?? 7\n}",
    "rust": "fn look(m: &std::collections::HashMap<&str, i64>, a: i64) -> i64 {\n    if m.contains_key(\"a\") && a > 0 {\n        return m[\"a\"];\n    }\n    7\n}",
    "scala": "def look(m: Map[String, Int], a: Int): Int = {\n  if (m.contains(\"a\") && a > 0) m(\"a\") else if (a == 0) m.size else m.getOrElse(\"b\", 7)\n}",
    "dart": "int look(Map<String, int> m, int a) {\n  if (m.containsKey(\"a\")) { return m[\"a\"]!; }\n  if (a == 0) { return m.length; }\n  return m[\"b\"] ?? 7;\n}",
    "julia": "function look_(m::Dict{String,Int}, a::Int)\n    if haskey(m, \"a\") && a > 0\n        return m[\"a\"]\n    end\n    return get(m, \"b\", 7)\nend",
    "powershell": "function Get-Plook([hashtable]$m, [int]$a) {\n    if ($m.ContainsKey(\"a\") -and $a -gt 0) { return $m[\"a\"] }\n    if ($a -eq 0) { return $m.Count }\n    return 7\n}",
    "cpp": "int look_(const std::map<std::string, int>& m, int a) {\n  if (m.contains(\"a\") && a > 0) { return m.at(\"a\"); }\n  return 7;\n}",
}


def table(p, m):
    """A map from texts to numbers, as the language writes it."""
    n, some = p.name, [(f'"{k}"', number(p, v)) for k, v in m.items()]
    way = {"python": ("{", ": ", "}"), "javascript": ("new Map([", None, "])"), "java": ("java.util.Map.of(", ", ", ")"), "kotlin": ("mapOf<String, Int>(", " to ", ")"),
           "csharp": ("new System.Collections.Generic.Dictionary<string, int>{", None, "}"), "go": ("map[string]int{", ": ", "}"), "ruby": ("{", " => ", "}"), "php": ("[", " => ", "]"),
           "rust": ("&std::collections::HashMap::from([", None, "])"), "scala": ("Map[String, Int](", " -> ", ")"), "dart": ("<String, int>{", ": ", "}"), "julia": ("Dict{String,Int}(", " => ", ")"),
           "powershell": ("@{", " = ", "}"), "cpp": ("std::map<std::string, int>{", None, "}")}
    if n == "swift":
        return "[" + (", ".join(f"{k}: {v}" for k, v in some) or ":") + "]"
    if n == "typescript":
        return "new Map<string, number>([" + ", ".join(f"[{k}, {v}]" for k, v in some) + "])"
    a, mid, b = way[n]
    pair = {"javascript": "[{}, {}]", "rust": "({}, {})"}.get(n, "{{{}, {}}}") if mid is None else "{}" + mid + "{}"
    return a + ("; " if n == "powershell" else ", ").join(pair.format(k, v) for k, v in some) + b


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
    elif n == "julia":
        ex |= {"quot": "a \u00f7 b", "floor": "fld(a, b)", "modu": "mod(a, b)"}
        del ex["left"], ex["right"]
    elif n == "zig":
        ex |= {"quot": "@divTrunc(a, b)", "floor": "@divFloor(a, b)", "rest": "@rem(a, b)", "modu": "@mod(a, b)", "least": "@min(a, b)", "mixed": "a + b * 2 - @rem(a, 7)", "neg": "-a + b * 0"}
        del ex["left"], ex["right"], ex["size"]
    elif n == "ada":
        ex |= {"rest": "A rem B", "modu": "A mod B", "least": "Integer'Min (A, B)", "size": "abs A", "mixed": "A + B * 2 - A rem 7", "sign": "-A mod 7 + B"}
        del ex["left"], ex["right"]
    elif n == "cobol":
        ex |= {"rest": "FUNCTION REM(A, B)", "modu": "FUNCTION MOD(A, B)", "floor": "FUNCTION INTEGER(A / B)", "cut": "FUNCTION INTEGER-PART(A / B)", "least": "FUNCTION MIN(A, B)", "size": "FUNCTION ABS(A)",
               "mixed": "A + B * 2 - FUNCTION REM(A, 7)", "chain": "A - B - 1", "add": "A + B", "sub": "A - B", "mul": "A * B", "quot": "A / B", "neg": "- A", "sign": "- A * 2 + B"}
        del ex["left"], ex["right"]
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
        "julia": "function {f}_(a::Int, b::Int)\n    {e}\nend", "zig": "pub fn {f}(a: i64, b: i64) i64 {{\n    return {e};\n}}",
        "ada": "function P_{f} (A, B : Integer) return Integer is\nbegin\n   return {e};\nend P_{f};",
        "cobol": "       IDENTIFICATION DIVISION.\n       PROGRAM-ID. P-{f}.\n       DATA DIVISION.\n       LINKAGE SECTION.\n       01 A PIC S9(9) COMP-5.\n       01 B PIC S9(9) COMP-5.\n"
                 "       01 R PIC S9(9) COMP-5.\n       PROCEDURE DIVISION USING A B R.\n           COMPUTE R = {e}.\n       END PROGRAM P-{f}.",
    }[n]
    text = "\n\n".join(say + one.format(f=k, e=var(v) if n in ("php", "perl", "powershell") else v) for k, v in ex.items())
    if n in CHOICE:
        text += "\n\n" + say + CHOICE[n]
    if n in LOOKS:
        text += f"\n\n{c} rattle: (m: [text: int], a: int) -> int\n" + LOOKS[n]
    names = [f"{k}_" for k in (*ex, *(['pick'] if n in CHOICE else []))]
    head, foot = {"php": ("<?php\n", ""), "java": ("final class Probe {\n", "\n}\n"), "csharp": ("using System;\nusing System.Collections.Generic;\npublic static class Probe {\n", "\n}\n"), "go": ("package examples\n\n", "\n"),
                  "scala": ("object Probe {\n", "\n}\n"), "lua": ("local M = {}\n\n", "\n\nreturn M\n"), "matlab": ("1;\n\n", "\n"), "fortran": ("module probe\n  implicit none\ncontains\n\n", "\nend module\n"),
                  "ada": ("package body Probe is\n\n", "\n\nend Probe;\n"),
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
    if v == -2 ** 63 and p.name in ("php", "lua", "go", "swift", "rust", "dart", "julia"):
        return "(-9223372036854775807 - 1)"
    return str(v) if v >= 0 or p.name in ("shell", "powershell") else f"({v})"


def items(p, xs):
    s = ", ".join(number(p, x) for x in xs)
    return {"javascript": f"[{s}]", "typescript": f"[{s}]", "python": f"[{s}]", "java": f"new int[]{{{s}}}", "php": f"[{s}]", "csharp": f"new int[]{{{s}}}", "cpp": f"std::vector<int>{{{s}}}",
            "c": f"(int[]){{{s or 0}}}", "objc": f"(int[]){{{s or 0}}}", "ruby": f"[{s}]", "swift": f"[{s}]", "go": f"[]int{{{s}}}", "r": f"c({s})" if xs else "integer(0)", "shell": " ".join(map(str, xs)),
            "kotlin": f"intArrayOf({s})", "scala": f"Array[Int]({s})", "powershell": f"([int[]]@({s}))", "dart": f"<int>[{s}]", "rust": f"&[{s}]", "sql": f"array[{s}]::int[]", "matlab": f"[{s}]", "perl": f"[{s}]",
            "lua": f"{{{s}}}", "fortran": f"[integer :: {s}]", "pascal": f"[{s}]", "julia": f"Int[{s}]", "zig": f"&[_]i64{{{s}}}",
            "ada": "Stock.Prices'(" + (", ".join(f"{i} => {x}" for i, x in enumerate(xs, 1)) or "1 .. 0 => 0") + ")", "cobol": list(xs)}[p.name]


def program(p, stem, text, calls, d):
    """Writes the files; the command that prints one answer per line is the result."""
    n = p.name
    args = [(f, [items(p, a) if isinstance(a, list) else table(p, a) if isinstance(a, dict) else number(p, a) for a in xs]) for f, xs in calls]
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
        ext, cc = {"c": ("c", "cc"), "cpp": ("cpp", "c++ -std=c++20"), "objc": ("m", "clang")}[n]
        cc = tool(cc.split()[0]) + "".join(" " + x for x in cc.split()[1:])
        src = put(f"t.{ext}", "#include <stdio.h>\n#include <stdlib.h>\n" + ("#include <map>\n#include <string>\n#include <vector>\n" if n == "cpp" else "") + text + "\nint main(void) {\n" + dot('printf("%d\\n", {f}({a}));') + "\nreturn 0;\n}\n")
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
    if n == "julia":
        return [tool("julia"), "--startup-file=no", "-O0", put("t.jl", text + "\n" + dot("println({f}({a}))"))]
    if n == "zig":
        src = put("t.zig", 'const std = @import("std");\n' + text + "\npub fn main() void {\n" + dot('std.debug.print("{{}}\\n", .{{{f}({a})}});') + "\n}\n")
        kept = TOOLS / "zig-cache" if TOOLS.is_dir() else d / "zig-cache"
        return sh(f"cd {d}", f"{tool('zig')} build-exe {src} -femit-bin={d}/t --cache-dir {d}/c --global-cache-dir {kept}", f"{d}/t 2>&1")
    if n == "ada":
        kinds = "\n".join(re.findall(r"(?m)^ *type .*;$", text))
        heads = "\n".join(h + ";" for h in re.findall(r"(?m)^ *(function .*?) is$", text))
        put(f"{stem.lower()}.adb", re.sub(r"(?m)^ *type .*;$", "", text))
        put(f"{stem.lower()}.ads", f"package {stem} is\n{kinds}\n{heads}\nend {stem};\n")
        put("main.adb", f"with Ada.Text_IO; with {stem};\nprocedure Main is\nbegin\n" + dot(f"Ada.Text_IO.Put_Line (Integer'Image ({stem}.{{f}} ({{a}})));") + "\nend Main;\n")
        return sh(f"cd {d}", f"export PATH={Path(tool('gnatmake')).parent}:$PATH", "(gnatmake -q main.adb > log 2>&1 || (cat log; false))", "./main")
    if n == "cobol":
        out, pic = [], "PIC S9(9) COMP-5."
        for f, a in args:
            names = []
            for i, x in enumerate(a):
                if isinstance(x, list):
                    out += [f"MOVE {v} TO PRICE({j})" for j, v in enumerate(x, 1)]
                names.append("XS" if isinstance(x, list) else f"A{i}")
                out += [] if isinstance(x, list) else [f"MOVE {str(x).strip('()')} TO A{i}"]
            name = next(m for m in re.findall(r"PROGRAM-ID\. ([\w-]+)\.", text) if m.lower().replace("-", "_") == f)
            out += [f'CALL "{name}"', *(f"    USING {x}" if not i else f"      {x}" for i, x in enumerate([*names, "R"])), "MOVE R TO SHOWN", "DISPLAY SHOWN"]
        main = ["IDENTIFICATION DIVISION.", "PROGRAM-ID. MAIN.", "DATA DIVISION.", "WORKING-STORAGE SECTION.", *(f"01 A{i} {pic}" for i in range(5)), f"01 R {pic}", "01 SHOWN PIC -(10)9.",
                "01 XS.", f"   05 PRICE PIC S9(9) COMP-5 OCCURS 100 TIMES.", "PROCEDURE DIVISION.", *("    " + x for x in out), "    STOP RUN.", "END PROGRAM MAIN."]
        src = put("t.cbl", "".join(f"       {x}\n" for x in main) + text)
        cobc = Path(tool("cobc"))
        return sh(f"cd {d}", f"export PATH={cobc.parent}:$PATH", f"cobc -x -o t {src}", "./t")
    raise NotImplementedError(n)


def scala_library():
    home = Path(tool("scalac")).resolve().parent.parent
    return ":".join(str(x) for x in home.rglob("*.jar") if re.search(r"/(scala3?-library)[^/]*\.jar$", str(x)))


# ---------------------------------------------------------------- inputs

EDGES = [("lo", -1), ("lo", 1), ("hi", -1), ("lo", "lo"), ("hi", "hi"), ("hi", "lo"), ("lo", "hi"), (-1, "lo"), (0, -1), (-7, 2), (7, -2), (-7, -2), (-7, 7), (0, "lo"), ("lo", 2), ("lo", 7), ("lo", 0)]


def ends(p, t):
    """The least and the greatest number of a type, in the language p."""
    bits = t[1] or p.int[1] or 70
    if p.name == "scala" or p.name == "java":
        bits = 32
    lo, hi = -(1 << bits - 1), (1 << bits - 1) - 1
    if bits in (53, 54):
        hi = 2 ** (bits - 1) - 1
        lo = -hi
    if p.name == "r":
        lo += 1
    if p.name == "cobol":                                      # what its PICTURE holds
        hi = 10 ** next(d for d in range(18, 0, -1) if 10 ** d - 1 <= hi) - 1
        lo = -hi
    return lo, hi


def value(p, t, rnd):
    if t[0] == "opt":
        t = t[1]
    if t[0] == "text":
        return rnd.choice(("", "a", "group", "seat "))
    if t[0] == "map":
        return {k: value(p, t[2], rnd) for k in ("a", "b", "c") if rnd.random() < 0.5}
    if t[0] == "list":
        return [value(p, t[1], rnd) for _ in range(rnd.choice((0, 1, 1, 2, 3, 5)))]
    if t[0] == "must":
        lo = max([c + (op == "gt") for op, c in t[2] if op in ("ge", "gt")], default=-10 ** 6)
        hi = min([c - (op == "lt") for op, c in t[2] if op in ("le", "lt")], default=10 ** 6)
        return rnd.choice((lo, hi, rnd.randint(lo, hi), rnd.randint(lo, min(hi, lo + 10))))
    lo, hi = ends(p, t)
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
            for turn in range(many + len(EDGES)):
                xs = [value(p, t, rnd) for _, t in g.sig.params]
                if turn < len(EDGES):                          # what chance would seldom meet: the ends of the numbers against -1
                    if [t[0] for _, t in g.sig.params] != ["int", "int"]:
                        continue
                    lo, hi = ends(p, g.sig.params[0][1])
                    xs = [{"lo": lo, "hi": hi}.get(x, x) for x in EDGES[turn]]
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
