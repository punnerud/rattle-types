"""C source to clang's own AST: `clang -Xclang -ast-dump=json -fsyntax-only`. Nothing of the source is compiled to
code or run here. The JSON is written to a file under scratch (never the home folder or /tmp) and read back.

clang writes a location's file and line only where they differ from the location printed before, so they are filled
in here in print order (`resolve`). The unit that comes out has the tables that the lowering needs: typedefs, enums,
records, file-level constants, and every function with a body.
"""
import json
import subprocess

from .rules import CLANG, SCRATCH, clang_env

LIMIT = 150 * 1024 * 1024      # bytes of JSON read into memory at once (about 1.5 GB as Python objects); a larger dump is skipped, and said so


class TooBig(Exception):
    pass


class ParseError(Exception):
    pass


def dump(path, flags=(), out=None, limit=LIMIT):
    """The AST of one C file, as clang's JSON (a dict). Raises ParseError if clang finds an error."""
    out = out or SCRATCH / "ast" / (path.name + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        r = subprocess.run([CLANG, "-Xclang", "-ast-dump=json", "-fsyntax-only", "-w", *flags, str(path)], stdout=f,
                           stderr=subprocess.PIPE, env=clang_env())
    if r.returncode != 0:
        raise ParseError(r.stderr.decode("utf-8", "replace")[:400])
    if out.stat().st_size > limit:
        raise TooBig(f"{out.stat().st_size} bytes of AST")
    with open(out, "rb") as f:
        tree = json.load(f)
    return tree


def resolve(tree, main):
    """Fill in "file" and "line" of every location, in the order clang printed them."""
    state = {"file": str(main), "line": 0}
    stack = [tree]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            if "offset" in x:                    # a bare location
                if "file" in x:
                    state["file"] = x["file"]
                else:
                    x["file"] = state["file"]
                if "line" in x:
                    state["line"] = x["line"]
                else:
                    x["line"] = state["line"]
            stack.extend(reversed(list(x.values())))
        elif isinstance(x, list):
            stack.extend(reversed(x))
    return tree


def place(node):
    """The spelling position of a node: (file, line, column, offset), or None."""
    loc = node.get("loc") or {}
    if "offset" not in loc:
        loc = loc.get("expansionLoc") or (node.get("range") or {}).get("begin") or {}
        loc = loc.get("expansionLoc", loc)
    if "offset" not in loc:
        return None
    return loc.get("file"), loc.get("line", 0), loc.get("col", 0), loc["offset"]


class Unit:
    """One translation unit: the tables of its declarations, and its functions with a body that the file itself
    defines (not those of the headers it includes)."""

    def __init__(self, path, flags=(), out=None, everywhere=False):
        self.path = path
        self.target = tuple(x for i, f in enumerate(flags) if f in ("-target", "--target") for x in flags[i:i + 2])
        self.tree = resolve(dump(path, flags, out), path)
        self.source = path.read_bytes()
        self.typedefs, self.enums, self.enum_values, self.records, self.constants = {}, {}, {}, {}, {}
        self.globals, self.functions, self.decls, self.pending = {}, [], {}, None
        for d in self.tree.get("inner", []):
            self.top(d, everywhere)

    def top(self, d, everywhere):
        k = d.get("kind")
        if k == "TypedefDecl":
            q = d["type"]["qualType"]
            if self.pending and q in (f"struct {d['name']}", f"union {d['name']}", f"enum {d['name']}"):
                # typedef struct { .. } T: clang calls the unnamed type `struct T`, and that is its only name
                (self.records if self.pending[0] == "record" else self.enums)[d["name"]] = self.pending[1]
                self.typedefs[d["name"]] = {"qualType": q}
            else:
                self.typedefs[d["name"]] = d["type"]
            self.pending = None
        elif k == "EnumDecl":
            self.enum(d)
        elif k == "RecordDecl":
            self.record(d)
        elif k == "VarDecl":
            self.globals[d["id"]] = d
        elif k == "FunctionDecl":
            self.decls.setdefault(d.get("name"), d)
            if any(c.get("kind") == "CompoundStmt" for c in d.get("inner", [])):
                self.decls[d.get("name")] = d
                p = place(d)
                if everywhere or p is None or p[0] == str(self.path):
                    self.functions.append(d)

    def enum(self, d):
        values, nxt = [], 0
        for c in d.get("inner", []):
            if c.get("kind") != "EnumConstantDecl":
                continue
            v = None
            for x in c.get("inner", []):
                v = const_value(x, self.enum_values)
            v = nxt if v is None else v
            self.enum_values[c["id"]] = v
            values.append(v)
            nxt = v + 1
        got = (values, d.get("fixedUnderlyingType", {}).get("qualType"))
        if d.get("name"):
            self.enums[d["name"]] = got
        else:
            self.pending = ("enum", got)

    def record(self, d):
        if not d.get("completeDefinition"):
            return
        fields = []
        for c in d.get("inner", []):
            if c.get("kind") == "FieldDecl":
                fields.append((c.get("name"), c["type"], bool(c.get("isBitfield"))))
            elif c.get("kind") in ("RecordDecl", "EnumDecl"):
                (self.record if c["kind"] == "RecordDecl" else self.enum)(c)
        if d.get("name"):
            self.records[d["name"]] = (d.get("tagUsed"), fields)
        else:
            self.pending = ("record", (d.get("tagUsed"), fields))


def const_value(x, enum_values):
    """The value of a constant expression as clang wrote it down (ConstantExpr carries it), or None."""
    k = x.get("kind")
    if k == "ConstantExpr" and "value" in x:
        return int(x["value"])
    if k == "IntegerLiteral":
        return int(x["value"])
    if k == "CharacterLiteral":
        return int(x["value"])
    if k in ("ConstantExpr", "ParenExpr", "ImplicitCastExpr") and x.get("castKind") in (None, "IntegralCast", "NoOp"):
        return const_value(x["inner"][0], enum_values)
    if k == "DeclRefExpr" and x.get("referencedDecl", {}).get("kind") == "EnumConstantDecl":
        return enum_values.get(x["referencedDecl"]["id"])
    if k == "UnaryOperator" and x.get("opcode") == "-":
        v = const_value(x["inner"][0], enum_values)
        return None if v is None else -v
    return None
