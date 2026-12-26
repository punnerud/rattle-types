"""Files of any language of profiles.py -> what is wrong in them, by the rule of cover (shared/cover.py).

A function with a `rattle:` line is covered as a whole: what it does, and what it calls. The words, the same in every language, each on
a comment line of its own above a function:

    rattle: (total: int, off: Percent) -> int     its type
    rattle:trust REASON                           nothing in it is checked; it still has its type
    rattle:type Percent = 0 <= self <= 100        a type for this file; `rattle.types` holds those of the whole project
"""
import os
import re
from pathlib import Path

from shared import cover, refine
from shared import tree as T
from shared.check import CAP, KEEP
from shared.tree import Language, Sig

from . import cobol, lower, maps
from . import sqlw
from .profiles import ALL, BY, DIALECTS, FUNCTIONS
from .syntax import Refused, Syntax, place, short, text, walk

PACK = "tree-sitter-language-pack==0.13.0"
NAME = r"[A-Za-z_][A-Za-z_0-9]*[?!]?"


LISTS = ("program", "statements", "statement_list", "source_file", "module", "block", "compound_statement", "declaration_list", "class_body", "template_body", "non_empty_declarative_part")


class NeedsParser(Exception):
    pass


def parser(grammar):
    try:
        import tree_sitter_language_pack
    except ImportError:
        raise NeedsParser(f"the parsers are not installed: pip install tree-sitter '{PACK}'") from None
    return tree_sitter_language_pack.get_parser(grammar)


def language_of(path, data=b""):
    """The profile for a file, or None. `.m` is Objective-C or MATLAB, and the text says which."""
    ext = os.path.splitext(path)[1].lower()
    got = [p for p in ALL if ext in p.ext]
    if len(got) > 1:
        return BY["objc"] if re.search(rb"^\s*(#import|#include|@interface|@implementation|//|/\*)", data, re.M) else BY["matlab"]
    if got and got[0].name == "sql":
        d = sqlw.dialect(data)
        return got[0] if d == "sql" else BY[d]
    return got[0] if got else None


def rules(p):
    errors = {"divisor": "a division by 0", "shift": "a shift by a count that is not allowed", "index": "an index that is not there",
              "overflow": "a number that the language cannot hold"}
    return Language(name=p.name, version="1", ints="wrap", index=p.index, text_mod="error", bool_is_int=False, division="trunc", errors=errors,
                    methods={("list", "append"): Sig("none", change=("by", 1), keeps=True)}, only={})


# ---------------------------------------------------------------- rattle.types

def read_types(source, where, types, known=None):
    """`type Percent = 0 <= self <= 100` and `strict src/**` -> the problems; `types` gets {name: conditions, or why it is not understood}."""
    out, strict = [], []
    for i, line in enumerate(source.splitlines(), 1):
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        if m := re.fullmatch(r"strict\s+(\S+)", s):
            strict.append(m[1])
        elif m := re.fullmatch(r"type\s+([A-Za-z_]\w*)\s*=\s*(.+)", s):
            out += one_type(m[1], m[2], (where, i, 1), types)
        else:
            out.append((where, i, 1, f"`{s[:60]}` is not understood: type NAME = CONDITION, or strict PATTERN"))
    return out, strict


def one_type(name, condition, at, types):
    if name in ("int", "bool", "text", "none", "list") or name in lower.WIDTHS:
        return [(*at, f"{name} is a type already")]
    if name in types and types[name] != condition:
        return [(*at, f"the type {name} is declared twice")]
    try:
        types[name] = refine.parse(condition, lambda n: types.get(n) if type(types.get(n)) is int else None)
    except refine.NotUnderstood as e:
        types[name] = f"the condition of {name} is not understood: {e}"
        return [(*at, types[name])]
    return []


class Project:
    """The nearest rattle.types above each file."""

    def __init__(self):
        self.seen, self.problems = {}, []

    def of(self, path):
        folder = os.path.dirname(os.path.abspath(path))
        while True:
            p = os.path.join(folder, "rattle.types")
            if os.path.isfile(p) or os.path.dirname(folder) == folder:
                break
            folder = os.path.dirname(folder)
        if p not in self.seen:
            types, strict = {}, []
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    bad, strict = read_types(f.read(), os.path.relpath(p) if not os.path.relpath(p).startswith("..") else p, types)
                self.problems += bad
            self.seen[p] = types, strict, folder
        types, strict, folder = self.seen[p]
        name = os.path.relpath(os.path.abspath(path), folder).replace(os.sep, "/")
        return types, any(matches(name, s) for s in strict), name


def matches(name, pattern):
    """`src/**` is everything below src, `*.py` a file of that name in any folder, `src/a.py` that file."""
    r = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return bool(re.fullmatch(r if "/" in pattern else f"(?:.*/)?{r}", name))


# ---------------------------------------------------------------- the functions of a file

class Function:
    def __init__(self, node, name, line):
        self.node, self.name, self.line = node, name, line
        self.sig, self.why, self.trust, self.said, self.weak = None, "", "", 0, False


def leaves(n):
    return [c for c in walk(n) if not c.children]


class File:
    def __init__(self, p, path, data, types):
        self.p, self.path, self.types, self.bad, self.data = p, path, dict(types), [], data
        self.syntax = Syntax(p)
        self.functions = []
        if p.name in DIALECTS:                                 # its words are read by sqlw.py
            self.tree = sqlw.root(data, p.name)
            for u in sqlw.find(p.name, data):
                f = Function(u.node, u.name, u.line)
                f.unit = u
                self.functions.append(f)
        else:
            self.tree = parser(p.grammar).parse(data).root_node
            self.find(self.tree)
        self.comments()

    def find(self, n):
        named = n.is_named and (n.type in FUNCTIONS or n.type == "Decl" and any(c.type == "FnProto" for c in n.children) and any(c.type == "Block" for c in n.children)) and not (n.type == "function" and not n.children) \
            and not (n.type == "function_statement" and n.parent.type == "function")
        if named:
            name = self.name_of(n)
            if name:
                line = self.top(n).start_point[0] + 1
                if self.p.name == "cobol":                     # its node may begin with the comments above it
                    line += next((i for i, l in enumerate(text(n).split("\n")) if re.search(r"(?i)\b(identification|id)\s+division", l) and l[6:7] != "*"), 0)
                self.functions.append(Function(n, name, line))
        for c in n.children:
            self.find(c)

    def top(self, n):
        """The node that a comment stands above: with its decorators, `export`, or `name <-`."""
        while n.parent is not None and n.parent.parent is not None and n.parent.type not in LISTS and (n.parent.start_point[0] == n.start_point[0] or n.parent.type == "decorated_definition"):
            n = n.parent
        return n

    def name_of(self, n):
        if self.p.name in ("julia", "zig", "ada", "cobol"):
            kind = {"julia": "signature", "zig": "FnProto", "ada": "function_specification", "cobol": "program_name"}[self.p.name]
            c = next((c for c in walk(n) if c.type == kind), None)
            if c is None:
                return None
            if self.p.name == "zig":
                c = c.child_by_field_name("function")
            if self.p.name == "ada":
                c = c.child_by_field_name("name")
            name = re.split(r"[({:]", text(c))[0].strip().strip("\"'")
            return self.p.fold(name.replace("-", "_") if self.p.name == "cobol" else name.split(".")[-1])
        for f in ("name", "declarator", "header") if self.p.name != "r" else ():
            c = n.child_by_field_name(f)
            while c is not None:
                d = next((x for x in (c.child_by_field_name(g) for g in ("declarator", "name")) if x is not None), None)
                if d is None:
                    break
                c = d
            if c is not None:
                return self.p.fold(re.split(r"::|[.:]", text(c))[-1])
        if n.type in ("arrow_function", "function_expression", "function_definition") and n.parent is not None:
            k = self.syntax.kids(n.parent)
            if len(k) >= 2 and k[-1] == n:
                return self.syntax.name(k[0])
        for c in n.children:
            if c.type in ("function_statement", "subroutine_statement", "function_name", "object_reference", "simple_identifier", "function_signature", "word"):
                return self.p.fold(text(c.child_by_field_name("name") or c))
        return None

    def comments(self):
        above = {}
        for c in walk(self.tree):
            if "comment" in c.type and not c.children or c.type in ("comment", "line_comment"):
                t = text(c)
                for i, line in enumerate(t.splitlines()):
                    if m := re.match(r"\W*rattle\s*:\s*(.*?)\s*(?:\*/|-->)?\s*$", line):
                        above[c.start_point[0] + 1 + i] = m[1], c.start_point[1] + 1
        source = [l.decode("utf-8", "replace") for l in self.data.splitlines()]      # the root node may begin below blank lines
        for i, line in enumerate(source, 1) if self.p.name == "cobol" else ():      # the parser does not give the words of a comment
            if m := re.match(r"(?:.{6}\*|.{6}.*?\*>)\s*rattle\s*:\s*(.*?)\s*$", line):
                above[i] = m[1], 8
        first = {}
        for f in self.functions:
            first.setdefault(f.line, f)
        for at, (words, col) in sorted(above.items()):
            place_ = self.path, at, col
            if words.startswith("dialect "):                   # says which SQL the file is, and not what a function may
                continue
            if m := re.fullmatch(r"type\s+([A-Za-z_]\w*)\s*=\s*(.+)", words):
                self.bad += one_type(m[1], m[2], place_, self.types)
                continue
            if self.p.name in ("go", "python", "java", "kotlin") and re.fullmatch(r"safe|type\b.*", words):
                continue                                       # said to the older reader of this language (cli/app)
            line = at + 1
            while line <= len(source) and (line in above or self.quiet(source[line - 1])):
                line += 1
            f = first.get(line)
            if f is None:
                self.bad.append((*place_, f"`rattle:{words[:40]}` does not stand above a function"))
            elif m := re.fullmatch(r"trust\s+(\S.*)", words):
                f.trust = m[1]
            elif words == "weak":
                f.weak = True
            elif words.startswith("("):
                if f.said:
                    self.bad.append((*place_, f"{f.name} has two rattle lines"))
                f.said, f.text = at, words
            else:
                self.bad.append((*place_, f"`rattle:{words[:40]}` is not understood: rattle: (name: type, ...) -> type, rattle:trust REASON, rattle:weak or rattle:type NAME = CONDITION"))
        for f in self.functions:
            if f.said:
                self.sign(f)
            elif (f.trust or f.weak) and self.p.name not in ("go", "python", "java", "kotlin"):
                self.bad.append((self.path, f.line, 1, f"{f.name} is marked rattle:{'trust' if f.trust else 'weak'} and has no rattle line, so it promises nothing"))

    def quiet(self, line):
        s = line.strip()
        return not s or s.startswith((self.p.comment, "/*", "*", "@", "#[", "[[", "template", "--", "'")) and not re.match(r"@(interface|implementation)", s)

    def sign(self, f):
        try:
            f.sig = lower.Signature(f.text, self.types, self.p.int)
        except lower.BadLine as e:
            f.why = str(e)
            self.bad.append((self.path, f.said, 1, f.why))
            return
        try:
            self.header(f)
            f.sig.flatten(self.p.fold if self.p.ignores_case else str)
            f.sig.trusted = bool(f.trust or f.weak)
        except lower.BadLine as e:
            f.why = str(e)
            self.bad.append((self.path, f.said, 1, f.why))
        except Refused as e:
            f.why = e.why
            self.bad.append((self.path, max(e.at[0], 1), 1, f"{f.name}: {e.why}"))

    def header(self, f):
        """The parameters of the function against its line, their widths, and where its body and its result are."""
        n, s, p = f.node, self.syntax, self.p
        if p.name == "cobol":
            return cobol.header(f)
        if p.name in DIALECTS:
            f.body, f.result = f.node, None
            return sqlw.header(p.name, f, f.sig, lower.whole)
        node = n
        if n.type == "function_signature":                     # Dart: the body stands beside it
            f.body = n.next_named_sibling
            node = n
        else:
            f.body = n.child_by_field_name("body") or next((c for c in n.children if c.type in ("block", "function_body", "script_block", "body_statement", "compound_statement", "Block")), n if p.name in ("fortran", "ada") else None)
        f.result, names = None, [q for q, _ in f.sig.params]
        if p.name == "shell":
            first = next((c for c in walk(f.body) if c.type == "declaration_command"), None)
            got = {}
            for c in s.named(first) if first is not None else []:
                if m := re.fullmatch(r'(\w+)=(?:"?\$\{?(\d)\}?"?|\("\$\{@:(\d)\}"\))', text(c)):
                    got[int(m[2] or m[3])] = m[1]
            rest = [int(m[1]) for c in s.named(first) if (m := re.search(r"@:(\d)", text(c)))] if first is not None else []
            if rest and rest != [len(names)]:
                raise Refused(n, "the list has to be the last parameter, and the only list")
            if [got.get(i + 1) for i in range(len(names))] != names:
                raise Refused(n, f"its first line must be: local {' '.join(f'{q}=${i}' for i, q in enumerate(names, 1))}")
            return
        if p.name == "perl":
            m = re.search(r"my\s*\(([^)]*)\)\s*=\s*@_\s*;", text(n))
            if names and (not m or [x.strip().lstrip("$") for x in m[1].split(",")] != names):
                raise Refused(n, f"its first line must be: my ({', '.join('$' + q for q in names)}) = @_;")
            return
        params = self.parameters(n)
        method = False
        if p.name in ("python", "rust") and params and re.fullmatch(r"self|cls|&\s*(mut\s+)?self", text(params[0])):
            method, params = text(params[0]) != "cls", params[1:]      # the object itself is not among the types
        skip = 0
        if len(params) + 1 == len(names) and f.sig.params[0][1][0] == "record" and self.receiver(n, names[0], method):
            f.sig.receiver, names, skip = names[0], names[1:], 1   # `self: {seats: Seats}`: the fields that a method reads
        if len(params) != len(names):
            raise Refused(n, f"its line has {len(names)} parameters and the function has {len(params)}")
        for (q, t), x in zip(f.sig.params[skip:], params):
            words = [text(c) for c in leaves(x) if re.fullmatch(r"[$@]?[A-Za-z_]\w*", text(c))]
            if p.fold(q) not in [p.fold(w.lstrip("$@")) for w in words]:
                raise Refused(x, f"the parameter {short(x)} is called {q} in its line")
        if p.ignores_case:
            f.sig.params = [(p.fold(q), t) for q, t in f.sig.params]
            f.sig.sizes = {p.fold(k): p.fold(v) if type(v) is str else v for k, v in f.sig.sizes.items()}
        for (q, t), x in zip(list(f.sig.params)[skip:], params):
            told = text(x)
            if p.name == "fortran":
                told = next((text(c) for c in walk(n) if c.type == "variable_declaration" and re.search(rf"\b{q}\b", text(c).split("::")[-1], re.I)), "")
                if f.sig.sizes.get(q) is None and lower.whole(t) is False and t[0] == "list" and re.search(rf"\b{q}\s*\(\s*\w+\s*\)", told, re.I):
                    raise Refused(x, f"{q} has a size in its declaration: write [int; n] in its line")
            inner = t[1] if t[0] in ("opt", "list") else t[2] if t[0] == "map" else t
            if t[0] == "map":                                  # the type of the values stands behind the one of the keys
                if p.name not in maps.NAMES:
                    raise Refused(x, f"maps are not read in {p.title}")
                m = re.search(r"(?:[,\]]|(?<!:):(?!:)[^:]*:|=>)\s*([\w.]+)[^,\]]*$", told)
                told = m[1] if m else told
                if p.name in ("java", "scala", "kotlin"):
                    told = {"Integer": "int", "Long": "long"}.get(told, told)
            if p.name == "ada" and t[0] == "list":             # the type of an array has a name of its own
                kind = text(x).split(":")[-1].split()[-1]
                m = re.search(rf"(?i)\btype\s+{re.escape(kind)}\s+is\s+array\s*\(\s*positive\s+range\s*<>\s*\)\s*of\s+(\w+)\s*;", self.data.decode("utf-8", "replace"))
                if not m:
                    raise Refused(x, f"{kind} has to be declared in this file: type {kind} is array (Positive range <>) of Integer;")
                told = m[1]
            if p.name == "julia" and "Abstract" in told:
                raise Refused(x, f"{short(x)}: an AbstractVector may start anywhere: write Vector{{Int}}")
            w = p.width([x_ for x_ in re.findall(r"[A-Za-z_]\w*", told) if p.fold(x_) != q])
            if p.native and lower.whole(inner):
                if w is None:
                    if p.name not in ("php", "powershell") or inner == t:
                        raise Refused(x, f"the type of the parameter {short(x)} is no whole number that is known here")
                else:
                    f.sig.native(q, w)
        self.result_type(f, n)

    def receiver(self, n, name, method):
        """Is `name` the object that the method `n` is called on?"""
        p = self.p
        if p.name in ("python", "rust"):
            return method and name == "self"
        if p.name == "go":
            r = n.child_by_field_name("receiver")
            return r is not None and name in [text(c) for c in leaves(r)][:2]
        if name != ("self" if p.name == "swift" else "this") or re.search(r"\bstatic\b", text(n).split("(")[0]):
            return False
        if p.name == "cpp" and "::" in text(n).split("(")[0]:
            return True
        while (n := n.parent) is not None:
            if re.search(r"class|struct|object_declaration|impl_item|enum|extension", n.type):
                return True
        return False

    def parameters(self, n):
        for f in ("parameters",):
            c = n.child_by_field_name(f)
            if c is not None:
                break
        else:
            c = next((c for c in walk(n) if c is not n and re.search(r"param|arguments|declArgs|formal_part|argument_list|ParamDeclList", c.type) and c.type != "parameter" and c.start_byte < (n.child_by_field_name("body") or n).start_byte + 10 ** 9), None)
            if c is None and not any(x.type == "parameter" for x in n.children):
                return []
        k = [x for x in (c.children if c is not None else n.children) if x.is_named and "comment" not in x.type]
        if n.type == "function_declaration" and self.p.name == "swift":
            k = [x for x in n.children if x.type == "parameter"]
        while len(k) == 1 and k[0].type in ("parameter_list", "formal_parameters", "parameters"):
            k = [x for x in k[0].children if x.is_named]
        out = []
        for x in k:
            names = [y for y in x.children if y.type == "identifier"]
            if self.p.name == "ada":
                names = [y for y in names if not re.search(r":", self.data[x.start_byte:y.start_byte].decode("utf-8", "replace"))]
            if self.p.name in ("go", "pascal", "ada") and len(names) > 1 and all(y.type in ("identifier", ",") for y in x.children[:2]):
                out += [One(x, y) for y in names]              # a, b int
            elif x.type not in ("open", "close", "comma"):
                out.append(x)
        return out

    def result_type(self, f, n):
        """The width of the result, and the variable that holds it where the language has one."""
        p = self.p
        r = f.sig.result
        if p.name == "matlab":
            o = next((c for c in n.children if c.type == "function_output"), None)
            f.result = text(o).split("=")[0].strip() if o is not None else None
        if p.name == "fortran":
            m = re.search(r"result\s*\(\s*(\w+)\s*\)", text(n).splitlines()[0], re.I)
            f.result = m[1].lower() if m else f.name
        if p.name == "pascal":
            f.result = "result"
        inner = r[1] if r[0] in ("opt", "list") else r
        if not p.native or not lower.whole(inner) or p.name == "shell":
            return
        body = f.body.start_byte if f.body is not None else n.end_byte
        if p.name == "fortran":
            head = "\n".join(x for x in text(n).splitlines() if re.search(rf"\b{f.result}\b", x, re.I) and ("::" in x or "function" in x.lower()))
            cut = b""
        else:
            cut = n.text[:max(0, body - n.start_byte)]
            for a, b in sorted({(x.start_byte - n.start_byte, x.end_byte - n.start_byte) for x in self.parameters(n)}, reverse=True):
                if a >= 0:
                    cut = cut[:a] + b" " + cut[b:]
        if p.name == "ada":
            head, cut = text(next(c for c in walk(n) if c.type == "result_profile")), b""
        head = head if p.name in ("fortran", "ada") else cut.decode("utf-8", "replace")
        w = p.width(re.findall(r"[A-Za-z_]\w*", head))
        if w is None:
            if p.name in ("php", "powershell", "scala", "julia"):
                return
            raise Refused(n, "the type of its result is no whole number that is known here")
        put = lambda x: ("must", *x[1:3], *w[1:]) if x[0] == "must" else w if x[0] == "int" else (x[0], put(x[1])) if x[0] in ("opt", "list") else x
        f.sig.result = put(r)


class One:
    """One of the names in `a, b int`, with the words of the whole."""

    def __init__(self, whole, name):
        colon = next((c.start_byte for c in whole.children if c.type == ":"), whole.end_byte)
        self.children, self.start_point, self.end_point = [name, *[c for c in whole.children if c.type not in ("identifier", ",") or c.type == "identifier" and c.start_byte > colon]], name.start_point, name.end_point
        self.start_byte, self.end_byte = whole.start_byte, whole.end_byte
        self.text = name.text + b" " + b" ".join(c.text for c in self.children[1:])


# ---------------------------------------------------------------- the check

WORDS = lambda p: cover.Words(trust=f"{p.comment} rattle:trust REASON", safe="rattle line", stop="fail", column=1, risk={
    "overflow": {54: "the number may be too large to be exact"}.get(p.int[1], "the number may leave its range"), "panic": "this error may be reached",
    "index": "the index may be out of range"})


class Checked:
    """The files of one language, and what is wrong in them."""

    def __init__(self, p, files, project, findings):
        self.p, self.out, self.warnings, self.files, self.findings = p, [], [], [], findings
        self.strict, quiet = {}, []                            # quiet: files that say nothing of types, but may call a function that does
        for path, data in files:
            types, strict, _ = project.of(path)
            if b"rattle" not in data and not strict:           # parsed only if it may call a function that has a line
                quiet.append((path, data, types))
                continue
            f = File(p, path, data, types)
            if self.speaks(f) or strict:
                self.files.append(f)
                self.strict[path] = strict
                self.out += f.bad
            else:
                quiet.append((path, data, types))
        self.by = {}
        for f in self.files:
            for g in f.functions:
                self.by.setdefault(g.name, []).append((f, g))
        typed = [g.name.encode() for f in self.files for g in f.functions if g.sig and not g.why]
        fold = lambda data: data.lower().replace(b"-", b"_") if p.name == "cobol" else data.lower() if p.ignores_case else data
        self.quiet = [File(p, path, data, types) for path, data, types in quiet if any(n in fold(data) for n in typed)]

    def speaks(self, f):
        return any(g.said or g.trust for g in f.functions) or f.bad

    def unit(self, f, g):
        return f"{g.name}@{f.path}:{g.line}"

    def places(self, f, g):
        """The names that a function may be called by from outside: its classes and modules, its file, its folder."""
        out, n = [], g.node
        while (n := n.parent) is not None:
            c = n.child_by_field_name("name") or (n.child_by_field_name("type") if "impl" in n.type else None)
            if c is not None and "function" not in n.type and "method" not in n.type:
                out.append(text(c))
        path = Path(f.path).resolve()
        out += [path.stem, path.parent.name]
        source = f.data.decode("utf-8", "replace")
        for m in re.finditer(r"(?im)^\s*(?:package|module|namespace|unit|defmodule|(?:pub\s+)?mod|package\s+body)\s+([\w.:\\]+)", source):
            out += re.split(r"[.:\\]+", m[1])
        for line in source.splitlines()[g.node.start_point[0]:g.node.start_point[0] + 3]:      # `function M.fare`, `int Rules::fare`
            if m := re.search(rf"(?i)\b{re.escape(g.name)}\b", line):
                out += re.findall(r"(\w+)\s*(?:\.|::|:)\s*$", line[:m.start()])
                break
        return {self.p.fold(x) for x in out}

    def resolver(self, f, caller=None):
        def resolve(name, n):
            *before, last = re.split(r"\.|::", name)
            got = self.by.get(last, [])
            if before:                                          # `Rules.fare`: only the fare that lies in something called Rules
                q = self.p.fold(before[-1])
                got = [x for x in got if (x[0] is f if q in ("this", "self", "me") else q in self.places(*x))]
                if not got:
                    raise Refused(n, f"{name}() is not in the files that were given: no {last} of theirs lies in a class, module or file called {before[-1]}")
            here = [x for x in got if x[0] is f] or got
            if not here:
                raise Refused(n, f"{name}() is not in the files that were given, or the checker does not know what it does")
            if len(here) > 1:
                raise Refused(n, f"{name}() is there more than once, so nobody can tell which one is meant")
            (h, g), = here
            if g.sig is None or g.why:
                raise Refused(n, f"{name}() has no rattle line" if not g.why else f"the rattle line of {name} is not understood")
            if g.weak and not self.strict[h.path] and caller is not None and not (caller.weak and not self.strict[f.path]):
                raise Refused(n, f"{name}() is marked rattle:weak, so only another weak function may call it")
            return self.unit(h, g), g.sig
        return resolve

    def run(self):
        units, covered, weak = [], 0, 0
        for f in self.files:
            for g in f.functions:
                if g.sig is None or g.why:
                    if self.strict[f.path] and not g.why:
                        self.out.append((f.path, g.line, 1, f"{g.name} is in a strict file and has no rattle line"))
                    continue
                u = self.one(f, g)
                if g.weak and not self.strict[f.path] and not g.trust and (u.tree is None or u.why):
                    # said aloud, never passed over: callers in weak code go by its line, and everybody else may not call it
                    self.warnings.append((f.path, g.line, 1, f"{g.name} is weak and NOT checked: {'; '.join(u.why) or 'the checker cannot read it'}"))
                    u.trust, u.why = True, ()
                    weak += 1
                else:
                    covered += not g.trust
                units.append(u)
            self.outside(f)
        for f in self.quiet:
            self.outside(f, True)
        self.units = units
        words = WORDS(self.p)
        KEEP[0], before = 4 * CAP, KEEP[0]                     # its functions are small, and every number that may go round makes three paths
        try:
            self.out += cover.problems(units, self.findings, words)
        finally:
            KEEP[0] = before
        # a field is one value in the proof, and is named as the code names it
        fields = {f"{r}__{x}": f"{r}.{x}" for f in self.files for g in f.functions if g.sig for r, some in g.sig.records.items() for x, _ in some}
        if fields:
            said = re.compile("|".join(rf"\b{re.escape(k)}\b" for k in fields))
            self.out = [(*x[:3], said.sub(lambda m: fields[m[0]], x[3])) for x in self.out]
        return sorted(set(self.out)), {"files": len(self.files), "covered": covered, "weak": weak, "functions": sum(len(f.functions) for f in self.files), "warnings": sorted(set(self.warnings)),
                                       "trusted": [(f.path, g.line, g.name, g.trust) for f in self.files for g in f.functions if g.trust and g.sig]}

    def one(self, f, g):
        name = self.unit(f, g)
        u = cover.Unit(name, g.name, f.path, g.line, None, (), "has a rattle line", bool(g.trust))
        if g.trust:
            return u
        why = []
        if errors := [c for c in walk(g.node) if c.type == "ERROR" or c.is_missing]:
            u.why = (f"line {errors[0].start_point[0] + 1}: the parser does not understand it",)
            return u
        try:
            body = self.body_of(f, g)
        except Refused as e:
            u.why = (f"line {e.at[0]}: {e.why}",)
            return u
        low = lower.Lower(self.p, g.sig, name, g.node, self.resolver(f, g), g.result)
        u.tree = low.function(body)
        u.calls = low.calls
        why = sorted(set(low.refused))
        u.why = tuple(f"line {at[0]}: {what}" for at, what in why[:6]) + ((f"and {len(why) - 6} more",) if len(why) > 6 else ())
        if u.tree is not None:
            u.always = self.gaps(f, g, u.tree)
        return u

    def body_of(self, f, g):
        """The statements of a function, as its language reads them."""
        if self.p.name == "cobol":
            return cobol.body(g, self.resolver(f, g))
        if self.p.name in DIALECTS:
            return sqlw.body(self.p.name, g)
        return [] if g.body is None else f.syntax.body(f.syntax.named(g.body)) if g.body is g.node else f.syntax.block(g.body)

    def gaps(self, f, g, tree):
        """What the text has and the tree has not: a gap in the reader must not be a gap in the check."""
        have = {"division": set(), "index": set()}
        for x in T.walk(tree.body):
            if isinstance(x, T.Op) and x.op in T.DIVISIONS:
                have["division"].add(x.at[0])
            if isinstance(x, T.Item):
                have["index"].add(x.at[0])
        out, s = [], f.syntax
        for c in walk(g.body):
            line = c.start_point[0] + 1
            if not c.children and s.ops.get(text(c).lower()) in ("/", "%", "//") and c.parent is not None and len(s.kids(c.parent)) >= 3 and "string" not in c.type:
                if not any(l in have["division"] for l in range(c.parent.start_point[0] + 1, line + 1)):
                    out.append((line, c.start_point[1] + 1, "a division that the checker did not come to: is this code ever reached?"))
            elif s.what(c) == "index" and c.children and not text(c).endswith("[@]") and not any(l in have["index"] for l in range(line, c.end_point[0] + 2)):
                out.append((line, c.start_point[1] + 1, "an item that the checker did not come to: is this code ever reached?"))
        return tuple(out)

    def means(self, f, got, recv, name):
        """Is it that function that is called? Not where the file has one of its own by the name, and `x.split()` is no call of our
        `split` unless x is the module, class or folder that it stands in."""
        h, g = got
        if h is not f and any(x.name == g.name for x in f.functions):
            return False
        if recv is None:
            return True
        where = os.path.abspath(h.path)
        homes = {os.path.splitext(os.path.basename(where))[0], os.path.basename(os.path.dirname(where)), *(text(c) for c in self.classes(g.node))}
        return re.split(r"\.|::|->", text(recv))[-1].lstrip("$").lower() in {x.lower() for x in homes}

    def classes(self, n):
        while (n := n.parent) is not None:
            if "class" in n.type or "module" in n.type or "object" in n.type:
                c = n.child_by_field_name("name")
                if c is not None:
                    yield c

    def outside(self, f, quiet=False):
        """Calls of functions with a rattle line from code that has none: nobody shows that the arguments fit."""
        inside = [(g.node.start_byte, (g.body or g.node).end_byte) for g in f.functions if g.sig and not g.why and not g.trust]
        if self.p.name in DIALECTS:
            for name, line, col, byte in sqlw.calls(f.data, self.p.name):
                got = self.by.get(name, [])
                if len(got) == 1 and got[0][1].sig and not any(a <= byte < b for a, b in [*inside, *((g.node.start_byte, g.node.start_byte + len(g.node.text.split(b" ... ")[0])) for g in f.functions)]) \
                        and any(t[0] == "must" for _, t in got[0][1].sig.params) and not any(g.node.start_byte <= byte and g.name == name and g.line == line for g in f.functions):
                    (self.out if self.strict.get(f.path) else self.warnings).append((f.path, line, col + 1, f"{name} is called by code without a rattle line, so nobody shows that its arguments fit"))
            return
        for c in walk(f.tree):
            if f.syntax.what(c) != "call" or any(a <= c.start_byte < b for a, b in inside):
                continue
            try:
                recv, name, args = f.syntax.callee(c)
            except (Refused, IndexError, AttributeError):
                continue
            got = [(h, g) for h, g in self.by.get(self.p.fold(name), []) if g.sig and not g.why]
            if len(got) != 1 or len(args) != len(got[0][1].sig.params) or not self.means(f, got[0], recv, name) or not any(t[0] == "must" or t[0] == "opt" and t[1][0] == "must" for _, t in got[0][1].sig.params):
                continue
            sig, at = got[0][1].sig, place(c)
            unknown = False
            for (q, t), a in zip(sig.params, args):
                t = t[1] if t[0] == "opt" else t
                if t[0] != "must":
                    continue
                try:
                    v = f.syntax.expr(a)
                except (Refused, IndexError, AttributeError):
                    v = ("?",)
                if v[0] == "int":
                    if quiet and not refine.holds(t[2], v[1]):
                        unknown = True                         # the name may be another one there: nothing says that the file knows the types
                    elif not refine.holds(t[2], v[1]):
                        self.out.append((f.path, at[0], at[1] + 1, f"{v[1]} is no {t[1]}: {t[1]} needs {refine.shown(t[2])}"))
                else:
                    unknown = True
            if unknown:
                (self.out if self.strict.get(f.path) else self.warnings).append((f.path, at[0], at[1] + 1, f"{name} is called by code without a rattle line, so nobody shows that its arguments fit"))
