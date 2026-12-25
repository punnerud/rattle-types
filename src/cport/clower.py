"""C (clang's JSON AST, cport/cdump.py) to the checking tree (shared/tree.py).

A function is either lowered whole or refused by name (`Refused`): C has no "unknown but harmless" statement, since
what this module cannot read may be undefined behaviour. The rules are stated in cport/rules.py. Three things carry
them:

  types     never inferred. Every expression node of clang's AST has its type, and every promotion and conversion is
            an ImplicitCastExpr that is lowered where it stands
  ranges    each lowered expression comes with a static interval (lo, hi) of its unbounded value, from the types and
            constants alone. A `Fits` (obligation) or a `Wrap` (reduction) is written only where the interval leaves
            the width; `(int) c + (int) d` on two chars cannot overflow and has neither
  order     side effects are statements. Operands are lowered left to right, the right side of an assignment to an
            array item before its index: the order of clang's code

Two passes. A function is first lowered as it always was (structs of integers by value, one variable per field). Only
if that is refused it is tried again with `records`: every struct is a record of the shared tree (Record, Field, Ref,
NonNil), and pointers to structs are references. So nothing that was lowered before changes its tree. The rules of
the second pass are in cport/rules.py (struct values, null, address, lifetime, alias classes, order).
"""
import dataclasses
import re

from shared import tree as T
from shared import types as Y
from .cdump import const_value, place
from .planted import ACTIVE
from .proposed import Fits, Wrap, function, number_sites
from .rules import BOOL, VOID, alias_class, int_types, limits, wrap

ARITH = {"+": "add", "-": "sub", "*": "mul", "&": "bitand", "|": "bitor", "^": "bitxor"}
COMPARE = {"<": "lt", ">": "gt", "<=": "le", ">=": "ge", "==": "eq", "!=": "ne"}
FLOATS = {"float", "double", "long double", "_Float16", "__float128", "_Complex", "__fp16", "__bf16", "half"}
LENGTH = re.compile(rb"\[\s*(static\b)?\s*(?:(?:const|restrict|__restrict)\s+)*([A-Za-z_]\w*|\d+)\s*\]\s*$")


class Claims:
    """What C's declarations say beyond a kind (tree.Function.claims): the items of an array parameter are integers.
    C has no classes, so `member` knows nothing."""

    def __init__(self):
        self.params = {}

    def member(self, cls, name):
        return None

    def __repr__(self):                      # by content: hashing.exact writes it out, and an address is no content
        return f"Claims({sorted(self.params.items())!r})"


def ref_claim(text):
    """A pointer to a struct, or a struct by value, as a claim of class `declared`: a reference to a record."""
    return Y.Ty("ref"), (("declared", text),)


def item_claim(item, text):
    """The declared type of an array, as a claim of class `declared`."""
    return Y.Ty("list", item=Y.Ty("bool" if item == BOOL else "int")), (("declared", text),)


class Refused(Exception):
    """The function is outside the subset. `reason` is one of a small set of names, `detail` says where."""

    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def simple(t):
    return isinstance(t, (T.Const, T.Name))


def again(t):
    """A second node for the same simple expression: two places in the tree never share one node."""
    return dataclasses.replace(t)


def log2(n):
    return n.bit_length() - 1


def is_ref(ty):
    """A pointer to a struct."""
    return ty[0] == "ptr" and ty[1][0] == "struct"


def chain(t):
    """(variable, (field, ..)) if t is a field of a field .. of a variable, with nothing else in it; else None."""
    path = []
    while isinstance(t, T.Field):
        path.append(t.name)
        t = t.e
    return (t.id, tuple(reversed(path))) if isinstance(t, T.Name) else None


def clone(t):
    """A second tree for the same variable or field chain."""
    return dataclasses.replace(t, e=clone(t.e)) if isinstance(t, T.Field) else dataclasses.replace(t)


def safe(t):
    """No obligation and no call in t: evaluating it cannot fail."""
    return not any(isinstance(n, (Fits, T.NonNil, T.Item, T.Call)) or isinstance(n, T.Op) and n.op in T.DIVISIONS for n in T.walk(t))


def bare(n):
    """A clang expression without the parentheses and the casts that change no value."""
    while n.get("kind") in ("ParenExpr", "ConstantExpr") or n.get("kind") == "ImplicitCastExpr" and n.get("castKind") in ("LValueToRValue", "NoOp"):
        n = n["inner"][0]
    return n


class Types:
    """clang's type spellings as the subset's types."""

    def __init__(self, unit):
        self.unit, self.ints = unit, int_types(unit.target)

    def of(self, node):
        t = node["type"]
        return self.parse(t.get("desugaredQualType") or t["qualType"])

    def parse(self, s, depth=0):
        s = s.strip()
        if depth > 40:
            raise Refused("a type outside the subset", s)
        if "(unnamed" in s or "(anonymous" in s:
            raise Refused("an unnamed struct, union or enum")
        if re.search(r"\(\*\)\s*\[", s):
            raise Refused("an array of arrays")
        if "(" in s:
            raise Refused("a function pointer" if "(*" in s or "(^" in s else "a function type", s)
        m = re.fullmatch(r"(.*)\[([^\]]*)\]", s)
        if m:
            item = self.parse(m.group(1), depth + 1)
            if item[0] == "arr":
                raise Refused("an array of arrays")
            if not m.group(2).strip().isdigit():
                if m.group(2).strip() == "":
                    return ("arr", item, None)
                raise Refused("a variable-length array")
            return ("arr", item, int(m.group(2)))
        words = s.replace("*", " * ").split()
        while words and words[-1] in ("const", "restrict", "__restrict", "_Nonnull", "_Nullable", "_Null_unspecified"):
            words.pop()
        if "volatile" in words:
            raise Refused("volatile")
        if "_Atomic" in words:
            raise Refused("an atomic type")
        if words and words[-1] == "*":
            to = [w for w in words[:-1] if w not in ("const", "restrict", "__restrict")]
            if len(to) == 2 and to[0] == "struct" and to[1] not in self.unit.records:
                return ("ptr", ("struct", to[1]))        # a struct that is only named: a pointer to it can be held and compared
            return ("ptr", self.parse(" ".join(words[:-1]), depth + 1))
        words = [w for w in words if w not in ("const", "restrict", "__restrict")]
        name = " ".join(words)
        if name in self.ints:
            return self.ints[name]
        if name == "_Bool":
            return BOOL
        if name == "void":
            return VOID
        if FLOATS & set(words):
            raise Refused("floating point")
        if "__int128" in words:
            raise Refused("a 128-bit integer")
        if words[:1] == ["struct"]:
            if name[7:] in self.unit.records and self.unit.records[name[7:]][0] == "struct":
                return ("struct", name[7:])
            raise Refused("a union" if name[7:] in self.unit.records else "a struct that is not defined here")
        if words[:1] == ["union"]:
            raise Refused("a union")
        if words[:1] == ["enum"]:
            return self.enum(name[5:])
        if name in self.unit.typedefs:
            t = self.unit.typedefs[name]
            return self.parse(t.get("desugaredQualType") or t["qualType"], depth + 1)
        raise Refused("a type outside the subset", name)

    def enum(self, name):
        """The integer type clang gives an enum in C: unsigned int unless an enumerator is negative, then int;
        the 64-bit ones if a value needs them. A fixed underlying type is taken as written."""
        if name not in self.unit.enums:
            raise Refused("an enum that is not defined here")
        values, fixed = self.unit.enums[name]
        if fixed:
            return self.parse(fixed)
        lo, hi = min(values, default=0), max(values, default=0)
        for t in (("int", "long") if lo < 0 else ("unsigned int", "unsigned long")):
            a, b = limits(self.ints[t])
            if a <= lo and hi <= b:
                return self.ints[t]
        raise Refused("a type outside the subset", "enum " + name)

    def fields(self, name):
        """[(field name, type)] of a struct of integer fields."""
        out = []
        for fname, t, bitfield in self.unit.records[name][1]:
            if bitfield:
                raise Refused("a bit-field")
            ty = self.parse(t.get("desugaredQualType") or t["qualType"])
            if ty[0] not in ("int", "bool") or not fname:
                raise Refused("a struct with a field that is no integer")
            out.append((fname, ty))
        return out

    def field(self, name, fname):
        """(field name, type, alias class, kind) of one field of a struct as a record. kind: int, bool, ref (a pointer
        to a struct) or record (a struct by value). The other fields are not looked at: a read of `p->x` says nothing
        of them."""
        if name not in self.unit.records or self.unit.records[name][0] != "struct":
            raise Refused("a struct that is not defined here")
        for f, t, bitfield in self.unit.records[name][1]:
            if f != fname:
                continue
            if bitfield:
                raise Refused("a bit-field")
            ty = self.parse(t.get("desugaredQualType") or t["qualType"])
            if ty[0] == "arr":
                raise Refused("an array inside a struct")
            if ty[0] == "ptr" and ty[1][0] != "struct":
                raise Refused({"void": "a void pointer", "ptr": "a pointer to a pointer"}.get(ty[1][0], "a pointer inside a struct that points to no struct"))
            if ty[0] not in ("int", "bool", "ptr", "struct"):
                raise Refused("a type outside the subset", str(ty))
            kind = {"int": "int", "bool": "bool", "ptr": "ref", "struct": "record"}[ty[0]]
            return f, ty, alias_class(ty, self.unit.target), kind
        raise Refused("an unnamed field")

    def layout(self, name):
        """Every field of a struct, as `field` gives it: what a copy of the struct reads."""
        if name not in self.unit.records or self.unit.records[name][0] != "struct":
            raise Refused("a struct that is not defined here")
        out = []
        for f, t, bitfield in self.unit.records[name][1]:
            if not f:
                raise Refused("a bit-field" if bitfield else "an unnamed field")
            out.append(self.field(name, f))
            if out[-1][3] == "record":
                self.layout(out[-1][1][1])
        if not out:
            raise Refused("a struct without fields")
        return out

    def leaves(self, name, path=()):
        """The paths (field, ..) to every field of a struct that is no struct itself."""
        out = []
        for f, ty, _, kind in self.layout(name):
            q = (*path, f"{name}.{f}")
            out += self.leaves(ty[1], q) if kind == "record" else [q]
        return out

    def sizeof(self, ty):
        if ty[0] == "int":
            return ty[1] // 8
        if ty == BOOL:
            return 1
        if ty[0] == "arr" and ty[2] is not None:
            return ty[2] * self.sizeof(ty[1])
        if ty[0] == "ptr":
            from .rules import platform
            return platform(self.unit.target)["bits"]["pointer"] // 8
        raise Refused("sizeof of a type whose layout is not modelled")


class Lowering:
    def __init__(self, unit, records=False):
        self.unit, self.types = unit, Types(unit)
        self.int = self.types.ints["int"]
        self.rec = records                    # the second pass: structs are records, pointers to them references

    # ---- a function
    def function(self, d):
        self.names, self.kinds, self.used, self.ntemp = {}, {}, set(), 0
        self.parts, self.blank, self.keeps, self.flows, self.whole = {}, set(), set(), {}, set()
        if d.get("variadic"):
            raise Refused("varargs")
        m = re.fullmatch(r"(.*?)\((.*)\)", d["type"]["qualType"].strip(), re.S)
        self.result = self.types.parse(m.group(1)) if m and "(" not in m.group(1) else None
        if self.result is None:
            raise Refused("a function pointer")
        if self.result[0] == "struct":
            if not self.rec:
                raise Refused("a struct as a result")
            self.types.layout(self.result[1])
        if self.result[0] in ("ptr", "arr") and not (self.rec and is_ref(self.result)):
            raise Refused("a void pointer" if self.rec and self.result[1] == VOID else "a pointer as a result")
        params, given, body, claims = [], [], None, Claims()
        at = self.at(d)
        ints, copies, mine = [], [], []
        self.params = [c["id"] for c in d.get("inner", []) if c.get("kind") == "ParmVarDecl"]
        for i, p in enumerate(c for c in d.get("inner", []) if c.get("kind") == "ParmVarDecl"):
            ty = self.types.of(p)
            name = self.declare(p, ty, p.get("name") or f"$p{i}")
            if ty[0] == "int":
                params.append((name, "int", "plain"))
                lo, hi = limits(ty)
                why = ("declared", f"{name}: {p['type']['qualType']}, {ty[1]} bits")
                given.append(("ge", T.Name(name, "local", at=at), T.Const(lo, at=at), why))
                given.append(("le", T.Name(name, "local", at=at), T.Const(hi, at=at), why))
                ints.append((name, p))
            elif ty == BOOL:
                params.append((name, "bool", "plain"))
            elif self.rec and (is_ref(ty) or ty[0] == "struct"):
                claims.params[name] = ref_claim(f"{name}: {p['type']['qualType']}, as declared")
                params.append((name, "ref", "plain"))
                if ty[0] == "struct":                    # the callee's own copy: no pointer of the caller reaches it
                    self.parts[name] = self.types.leaves(ty[1])
                    mine.append(name)
                    if "by reference" not in ACTIVE:
                        copies.append(T.Assign((T.Name(name, "local", at=at),), self.copy(T.Name(name, "local", at=at), ty[1], at), at=at))
            elif ty[0] == "ptr":
                claims.params[name] = item_claim(self.pointee(ty), f"{name}: {p['type']['qualType']}, as declared")
                params.append((name, "list", "plain"))
            elif ty[0] == "struct":
                for f, fty in self.types.fields(ty[1]):
                    params.append((f"{name}.{f}", "int" if fty != BOOL else "bool", "plain"))
            else:
                raise Refused("a type outside the subset", str(ty))
        entry = []
        for p in (c for c in d.get("inner", []) if c.get("kind") == "ParmVarDecl"):
            if self.kinds[p["id"]][0] == "ptr" and not is_ref(self.kinds[p["id"]]):
                got = self.length(p, ints)
                if got is not None:
                    given.append(got)
                    if isinstance(got[2], T.Name):       # `T a[n]`: n <= 0 is UB at entry (C17 6.7.6.2p5), so n >= 1
                        nty = next(self.kinds[q["id"]] for x, q in ints if x == got[2].id)
                        entry.append(T.Do(Fits(nty[1] - 1 if nty[2] else nty[1], False,
                                               T.Op("sub", T.Name(got[2].id, "local", at=at), T.Const(1, at=at), at=at), "index", at=at), at=at))
        for c in d.get("inner", []):
            if c.get("kind") == "CompoundStmt":
                body = c
            elif c.get("kind") not in ("ParmVarDecl", None) and not c["kind"].endswith("Attr") and not c["kind"].endswith("Comment"):
                raise Refused("a function with a part that is not read", c["kind"])
        if self.rec:
            self.pointers(body)
        out = (*copies, *entry, *self.block(body))
        have = {p[0] for p in params} | {(n, q) for n in mine for q in self.parts[n]}
        end = self.flow(out, have, [])
        if end is not None and self.result != VOID:
            if d.get("name") == "main":
                out += (T.Return(T.Const(0, at=at), at=at),)
            else:
                raise Refused("the end of a function with a result may be reached")
        f = function(d.get("name", "?"), tuple(params), out, given, at)
        f.claims = claims
        f.ctype = {"result": self.result, "params": [self.kinds[p["id"]] for p in d.get("inner", []) if p.get("kind") == "ParmVarDecl"]}
        f.mode = "records" if self.rec else "flat"       # flat: a struct parameter is one parameter per field
        f.keeps = frozenset(self.keeps)                  # the pointer parameters (by position) that may outlive the call
        return number_sites(f)

    # ---- records (the second pass): copies, and where pointers go
    def copy(self, place, sname, at):
        """A new Record of the fields read from the record that `place` is. A place that can fail (a dereference) is
        evaluated once, where the first field is read."""
        if chain(place) is not None:
            return self.record_of(lambda: clone(place), sname, at)
        t = self.temp()
        first = [T.Walrus(t, place, at=at)]
        return self.record_of(lambda: first.pop() if first else T.Name(t, "local", at=at), sname, at)

    def record_of(self, base, sname, at):
        fields, items = [], []
        for f, fty, cls, kind in self.types.layout(sname):
            q = f"{sname}.{f}"
            fields.append((q, cls))
            if kind == "record":
                items.append(self.record_of(lambda q=q, cls=cls: T.Field(base(), q, cls, "record", at=at), fty[1], at))
            else:
                items.append(T.Field(base(), q, cls, kind, at=at))
        return T.Record(sname, tuple(fields), tuple(items), at=at)

    def zero(self, ty, at):
        if ty[0] == "struct":
            lay = self.types.layout(ty[1])
            return T.Record(ty[1], tuple((f"{ty[1]}.{f}", cls) for f, _, cls, _ in lay), tuple(self.zero(fty, at) for _, fty, _, _ in lay), at=at)
        return T.Const(None if ty[0] == "ptr" else False if ty == BOOL else 0, at=at)

    def fieldwise(self, dst, src, sname, at):
        """dst = src for two records that exist: a store into each field, the fields of a struct inside it too."""
        out = []
        for f, fty, cls, kind in self.types.layout(sname):
            a, b = (T.Field(clone(x), f"{sname}.{f}", cls, kind, at=at) for x in (dst, src))
            out += self.fieldwise(a, b, fty[1], at) if kind == "record" else [T.Assign((a,), b, at=at)]
        return out

    def struct_value(self, n, at):
        """A struct expression as a value of its own: a new record."""
        x = bare(n)
        if x.get("kind") == "CallExpr":
            return self.call(x, False, record=True)[0]
        if x.get("kind") in ("InitListExpr", "CompoundLiteralExpr"):
            raise Refused("a compound literal")
        if x.get("kind") in ("ConditionalOperator", "BinaryConditionalOperator"):
            raise Refused("a conditional that gives a struct")
        place, sname = self.record_place(x)
        return self.copy(place, sname, at)

    def record_place(self, n):
        """(tree, struct name) of the record that a struct lvalue is."""
        n = bare(n)
        if n.get("kind") == "ArraySubscriptExpr":
            raise Refused("a pointer to a struct used as an array")
        if n.get("kind") not in ("DeclRefExpr", "MemberExpr", "UnaryOperator"):
            raise Refused("a struct as a value", n.get("kind", ""))
        lv = self.lvalue(n)
        if lv[0] != "rec":
            raise Refused("a struct as a value", n.get("kind", ""))
        return lv[1], lv[2][1]

    def member(self, n):
        """A field: `e.f`, or `p->f`, which dereferences p (NonNil)."""
        at, x = self.at(n), n["inner"][0]
        if n.get("isArrow"):
            p, pty, _ = self.ex(x)
            if not is_ref(pty):
                raise Refused("a field of something that is no struct variable")
            base, sname = p if "no nil" in ACTIVE else T.NonNil(p, at=at), pty[1][1]
        else:
            base, sname = self.record_place(x)
        f, fty, cls, kind = self.types.field(sname, n.get("name"))
        node = T.Field(base, f"{sname}.{f}", cls, kind, at=at)
        return ("rec" if kind == "record" else "field"), node, fty

    def address(self, x, at):
        """&x: only of a struct variable that lives for the whole call."""
        x = bare(x)
        if x.get("kind") == "MemberExpr":
            raise Refused("the address of a field")
        if x.get("kind") != "DeclRefExpr" or x["referencedDecl"]["id"] not in self.names or self.kinds[x["referencedDecl"]["id"]][0] != "struct":
            raise Refused("the address of a variable")
        if x["referencedDecl"]["id"] not in self.whole:
            raise Refused("the address of a variable that does not live for the whole call")
        ty = self.kinds[x["referencedDecl"]["id"]]
        return T.Ref(T.Name(self.names[x["referencedDecl"]["id"]], "local", at=at), at=at), ("ptr", ty), (0, 0)

    def pointers(self, body):
        """Before the body is lowered: which variables live for the whole call, and for every variable what flows
        into it, in any order: other variables, and "local" for the address of a variable."""
        self.whole = set(self.params) | {v["id"] for c in body.get("inner", []) if c.get("kind") == "DeclStmt"
                                         for v in c.get("inner", []) if v.get("kind") == "VarDecl"}
        stack = [body]
        while stack:
            x = stack.pop()
            k = x.get("kind")
            kids = [c for c in x.get("inner", []) if isinstance(c, dict)]
            if k == "VarDecl":
                for c in kids:
                    if not c.get("kind", "").endswith("Attr"):
                        self.flows.setdefault(x["id"], set()).update(self.origins(c))
            elif k == "BinaryOperator" and x.get("opcode") == "=" and bare(kids[0]).get("kind") == "DeclRefExpr":
                self.flows.setdefault(bare(kids[0])["referencedDecl"]["id"], set()).update(self.origins(kids[1]))
            stack += kids

    def origins(self, x):
        k = x.get("kind")
        kids = [c for c in x.get("inner", []) if isinstance(c, dict)]
        if k in ("ParenExpr", "ImplicitCastExpr", "CStyleCastExpr", "ConstantExpr") and kids:
            return self.origins(kids[0])
        if k == "DeclRefExpr" and x["referencedDecl"].get("kind") in ("VarDecl", "ParmVarDecl"):
            return {x["referencedDecl"]["id"]}
        if k == "UnaryOperator" and x.get("opcode") == "&":
            return {"local"}
        if k in ("ConditionalOperator", "BinaryConditionalOperator") or k == "BinaryOperator" and x.get("opcode") == ",":
            return set().union(*(self.origins(c) for c in kids[1:]))
        return set()                               # a field, a call's result, NULL: never the address of a local

    def held(self, x):
        """What the pointer expression x may hold: parameters (by position) and "local"."""
        seen, todo = set(), list(self.origins(x))
        while todo:
            v = todo.pop()
            if v not in seen:
                seen.add(v)
                todo += self.flows.get(v, ())
        return {"local"} & seen | {i for i, p in enumerate(self.params) if p in seen}

    def outlives(self, x, how):
        """The pointer x is returned or stored in a field: it must not be the address of a local."""
        got = self.held(x)
        if "local" in got:
            raise Refused("the address of a local as a result" if how == "result" else "the address of a local stored in a field")
        self.keeps |= got

    def passed(self, x, name, position):
        """The pointer x is an argument of a call: the address of a local only if the callee keeps it nowhere."""
        got = self.held(x)
        decl = self.unit.decls.get(name)
        low = lowered(self.unit, decl) if decl is not None and any(c.get("kind") == "CompoundStmt" for c in decl.get("inner", [])) else None
        kept = low is None or low[0] is None or position in low[0].keeps
        if kept and "local" in got:
            raise Refused("the address of a local passed to a call that may keep it", name)
        if kept:
            self.keeps |= got

    def pointee(self, ty):
        item = ty[1]
        if item[0] in ("int", "bool"):
            return item
        raise Refused({"struct": "a pointer to a struct", "ptr": "a pointer to a pointer", "void": "a void pointer",
                       "arr": "an array of arrays"}.get(item[0], "a type outside the subset"))

    def length(self, p, ints):
        """The claim that the declaration of an array parameter makes about its length, as an entry fact, or None.
        `T a[static n]` and `T a[n]`: at least n items. C checks neither; the fact is an assumption (declared)."""
        loc, r = p.get("loc", {}), p.get("range", {})
        b, e = r.get("begin", {}), r.get("end", {})
        if "offset" not in b or "offset" not in e or b.get("file") != str(self.unit.path) or e.get("file") != str(self.unit.path):
            return None
        text = self.unit.source[b["offset"]:e["offset"] + e.get("tokLen", 1)]
        m = LENGTH.search(text)
        if not m:
            return None
        name, at = self.names[p["id"]], self.at(p)
        word = m.group(2).decode()
        how = "[static %s]" % word if m.group(1) else "[%s]" % word
        if word.isdigit():
            n = T.Const(int(word), at=at)
        else:
            mine = [x for x, q in ints if q.get("name") == word]
            if not mine:
                return None
            if "wrong length" in ACTIVE:
                mine = [x for x, q in ints if q.get("name") != word] or mine
            n = T.Name(mine[0], "local", at=at)
            word = mine[0]
        return ("ge", T.Prim("len", (T.Name(name, "local", at=at),), at=at), n,
                ("declared", f"{name}: at least {word} items, as its declaration {how} says"))

    def declare(self, d, ty, name=None):
        name = name or d.get("name") or "$anon"
        k, base = 2, name
        while name in self.used:
            name, k = f"{base}${k}", k + 1
        self.used.add(name)
        self.names[d["id"]], self.kinds[d["id"]] = name, ty
        return name

    def temp(self):
        self.ntemp += 1
        return f"${self.ntemp}"

    def at(self, n):
        b = (n.get("range") or {}).get("begin") or {}
        b = b.get("expansionLoc", b)
        return (b.get("line", 0), b.get("col", 0))

    # ---- definite assignment, and whether the end can be reached
    def reads(self, x, have):
        if self.rec:
            return self.reads_records(x, have)
        for n in T.walk(x):
            if isinstance(n, T.Name) and n.where == "local" and n.id not in have and not n.id.startswith("$") \
                    and "uninitialised read" not in ACTIVE:
                raise Refused("a local that may be read before it is assigned", n.id)

    def reads_records(self, x, have):
        """The same with records: a struct variable is assigned field by field. A read of a field needs that field
        (every field under it, if it is a struct); a read of the variable itself needs them all."""
        def need(name, prefix):
            if name.startswith("$") or "uninitialised read" in ACTIVE:
                return
            if name not in have:
                raise Refused("a local that may be read before it is assigned", name)
            for q in self.parts.get(name, ()):
                if q[:len(prefix)] == prefix and (name, q) not in have:
                    raise Refused("a local that may be read before it is assigned", f"{name}: {q[-1]}")

        def go(y):
            if isinstance(y, T.Field) and chain(y) is not None:
                need(*chain(y))
            elif isinstance(y, T.Name):
                if y.where == "local":
                    need(y.id, ())
            elif isinstance(y, T.Loose):
                for f in dataclasses.fields(y):
                    if f.name != "at":
                        go(getattr(y, f.name))
            elif isinstance(y, (tuple, list)):
                for z in y:
                    go(z)
        go(x)

    def flow(self, body, have, loops):
        for s in body:
            if have is None:
                break
            have = self.flow1(s, have, loops)
        return have

    def flow1(self, s, have, loops):
        if isinstance(s, T.Assign):
            self.reads(s.e, have)
            new = set()
            for t in s.targets:
                if isinstance(t, T.Name):
                    new.add(t.id)
                    if t.id in self.parts and id(s) not in self.blank:      # a whole struct; blank: `struct S s;`
                        new |= {(t.id, q) for q in self.parts[t.id]}
                elif self.rec and isinstance(t, T.Field) and chain(t) is not None and chain(t)[0] in self.parts:
                    name, prefix = chain(t)
                    if name not in have:
                        raise Refused("a local that may be read before it is assigned", name)
                    new |= {(name, q) for q in self.parts[name] if q[:len(prefix)] == prefix}
                else:
                    self.reads(t, have)
            return have | new
        if isinstance(s, T.Do):
            self.reads(s.e, have)
            return have
        if isinstance(s, T.Return):
            self.reads(s.e, have)
            return None
        if isinstance(s, T.If):
            self.reads(s.c, have)
            a, b = self.flow(s.then, have, loops), self.flow(s.orelse, have, loops)
            return b if a is None else a if b is None else a & b
        if isinstance(s, T.While):
            forever = isinstance(s.c, T.Const) and s.c.v is True
            self.reads(s.c, have)
            loops.append([])
            self.flow(s.body, have, loops)
            exits = loops.pop()
            if not forever:
                return have
            if not exits:
                return None
            out = exits[0]
            for x in exits[1:]:
                out = out & x
            return out
        if isinstance(s, T.For):
            self.reads(s.seq, have)
            loops.append([])
            self.flow(s.body, have | {s.target.id}, loops)
            loops.pop()
            return have
        if isinstance(s, T.Break):
            loops[-1].append(have)
            return None
        if isinstance(s, T.Continue):
            return None
        raise Refused("a statement the flow check does not know", type(s).__name__)

    # ---- statements
    def block(self, n):
        out = []
        for c in n.get("inner", []):
            out += self.stmt(c)
        return out

    def sub(self, n):
        return tuple(self.stmt(n))

    def stmt(self, n):
        k, at = n.get("kind"), self.at(n)
        if k is None:
            return []
        if k == "CompoundStmt":
            return self.block(n)
        if k == "NullStmt":
            return []
        if k == "DeclStmt":
            out = []
            for d in n.get("inner", []):
                out += self.local(d)
            return out
        if k == "ReturnStmt":
            if not n.get("inner"):
                return [T.Return(T.Const(None, at=at), at=at)]
            if self.result == VOID:
                raise Refused("a value returned from a void function")
            self.order(n["inner"][0])
            if self.rec and self.result[0] == "struct":
                return [T.Return(self.struct_value(n["inner"][0], at), at=at)]
            if self.rec and self.result[0] == "ptr":
                self.outlives(n["inner"][0], "result")
            return [T.Return(self.ex(n["inner"][0])[0], at=at)]
        if k == "IfStmt":
            c = n["inner"]
            if len(c) > 3 or len(c) < 2:
                raise Refused("an if with a declaration")
            return [T.If(self.test(c[0]), self.sub(c[1]), self.sub(c[2]) if len(c) == 3 else (), at=at)]
        if k == "WhileStmt":
            c = n["inner"]
            if len(c) != 2:
                raise Refused("a while with a declaration")
            return [T.While(self.test(c[0]), self.sub(c[1]), (), at=at)]
        if k == "DoStmt":
            return self.do(n)
        if k == "ForStmt":
            return self.for_(n)
        if k == "SwitchStmt":
            return self.switch(n)
        if k == "BreakStmt":
            return [T.Break(at=at)]
        if k == "ContinueStmt":
            return [T.Continue(at=at)]
        if k in ("GotoStmt", "LabelStmt", "IndirectGotoStmt"):
            raise Refused("goto")
        if k in ("GCCAsmStmt", "MSAsmStmt"):
            raise Refused("inline asm")
        if k in ("CaseStmt", "DefaultStmt"):
            raise Refused("a case label outside the top of its switch")
        if k == "AttributedStmt":
            return [y for c in n.get("inner", []) if not c.get("kind", "").endswith("Attr") for y in self.stmt(c)]
        if k.endswith("Stmt") and k != "StmtExpr":
            raise Refused("a statement outside the subset", k)
        return self.effect(n)

    def test(self, n):
        self.order(n)
        return self.cond(n)

    def do(self, n):
        at = self.at(n)
        body, c = n["inner"]
        inner, test = self.sub(body), self.test(c)
        if not self.leaves(body, "ContinueStmt"):
            return [T.While(T.Const(True, at=at), (*inner, T.If(test, (), (T.Break(at=at),), at=at)), (), at=at)]
        first = self.temp()
        go = T.Logic("or_value", (T.Name(first, "local", at=at), test), at=at)
        return [T.Assign((T.Name(first, "local", at=at),), T.Const(True, at=at), at=at),
                T.While(go, (T.Assign((T.Name(first, "local", at=at),), T.Const(False, at=at), at=at), *inner), (), at=at)]

    def leaves(self, n, what):
        """Is there a break or continue in n that leaves n itself (not one of a loop, or for break a switch, inside)?"""
        def go(x):
            k = x.get("kind")
            if k == what:
                return True
            if k in ("WhileStmt", "DoStmt", "ForStmt") or k == "SwitchStmt" and what == "BreakStmt":
                return False
            return any(go(c) for c in x.get("inner", []) if isinstance(c, dict))
        return go(n)

    def for_(self, n):
        at = self.at(n)
        init, var, c, inc, body = n["inner"]
        if var.get("kind"):
            raise Refused("a for with a declaration in its condition")
        got = self.counting(init, c, inc, body)
        if got:
            return got
        out = self.stmt(init) if init.get("kind") else []
        test = self.test(c) if c.get("kind") else T.Const(True, at=at)
        steps = self.effect(inc) if inc.get("kind") else []
        inner = self.sub(body)
        if not steps or not self.leaves(body, "ContinueStmt"):
            return out + [T.While(test, (*inner, *steps), (), at=at)]
        first = self.temp()                    # a continue goes to the step: run it at the top of every turn but the first
        head = T.If(T.Name(first, "local", at=at), (T.Assign((T.Name(first, "local", at=at),), T.Const(False, at=at), at=at),),
                    tuple(steps), at=at)
        check = T.If(test, (), (T.Break(at=at),), at=at)
        return out + [T.Assign((T.Name(first, "local", at=at),), T.Const(True, at=at), at=at),
                      T.While(T.Const(True, at=at), (head, check, *inner), (), at=at)]

    def counting(self, init, c, inc, body):
        """for (T i = a; i < b; i++) with T i declared here, b a constant or a local scalar that the body leaves
        alone, i not assigned in the body, and i and b of one type: a range. i < b holds before each step, so the
        step cannot overflow and needs no obligation. Also i > b with i--. Returns the statements, or None."""
        if init.get("kind") != "DeclStmt" or len(init["inner"]) != 1 or c.get("kind") != "BinaryOperator" or not inc.get("kind"):
            return None
        v = init["inner"][0]
        if v.get("kind") != "VarDecl" or not v.get("inner") or v.get("storageClass"):
            return None
        ty = self.types.of(v)
        if ty[0] != "int" or ty[1] < self.int[1] or c.get("opcode") not in ("<", ">"):
            return None

        def ref(x, decl=None):
            """The id of the variable that x reads, with nothing done to it but the read."""
            while x.get("kind") == "ParenExpr":
                x = x["inner"][0]
            if x.get("kind") == "ImplicitCastExpr" and x.get("castKind") == "LValueToRValue":
                x = x["inner"][0]
            if x.get("kind") == "DeclRefExpr" and x["referencedDecl"].get("kind") in ("VarDecl", "ParmVarDecl"):
                return x["referencedDecl"]["id"]
            return None
        l, r = c["inner"]
        if ref(l) != v["id"]:
            return None
        bound = ref(r)
        fixed = const_value(r, self.unit.enum_values) is not None and r.get("kind") != "ImplicitCastExpr"
        if not fixed and (bound is None or bound not in self.kinds or self.kinds[bound] != ty):
            return None
        step = None
        if inc.get("kind") == "UnaryOperator" and inc.get("opcode") in ("++", "--") and inc["inner"][0].get("kind") == "DeclRefExpr" \
                and inc["inner"][0]["referencedDecl"]["id"] == v["id"]:
            step = 1 if inc["opcode"] == "++" else -1
        if step is None or (step == 1) != (c["opcode"] == "<"):
            return None
        if self.stores(body) & {v["id"], bound}:
            return None
        at = self.at(init)
        self.order(v["inner"][0])
        lo = self.ex(v["inner"][0])[0]
        hi = self.ex(r)[0]
        name = self.declare(v, ty)
        args = (lo, hi) if step == 1 else (lo, hi, T.Const(-1, at=at))
        if step == 1 and isinstance(lo, T.Const) and lo.v == 0:
            args = (hi,)                       # range(n), as Python spells it: the same tree for the same loop
        return [T.For(T.Name(name, "local", at=at), T.Prim("range", args, at=at), self.sub(body), (), at=at)]

    def stores(self, n):
        """The ids of the variables that n assigns (=, op=, ++, --) directly by name."""
        out = set()

        def go(x):
            k = x.get("kind")
            if k in ("BinaryOperator", "CompoundAssignOperator") and x.get("opcode", "").endswith("=") and x["opcode"] not in COMPARE \
                    or k == "UnaryOperator" and x.get("opcode") in ("++", "--"):
                t = x["inner"][0]
                while t.get("kind") == "ParenExpr":
                    t = t["inner"][0]
                if t.get("kind") == "DeclRefExpr":
                    out.add(t["referencedDecl"]["id"])
            for c in x.get("inner", []):
                if isinstance(c, dict):
                    go(c)
        go(n)
        return out

    def switch(self, n):
        """A switch whose arms each end in break, return or continue (no fall-through, but labels may stack) is a
        chain of ifs on the selector, read once."""
        at = self.at(n)
        if len(n["inner"]) != 2 or n["inner"][1].get("kind") != "CompoundStmt":
            raise Refused("a switch whose body is no block")
        sel_node, body = n["inner"]
        self.order(sel_node)
        sel = self.ex(sel_node)[0]
        out = []
        if not simple(sel):
            t = self.temp()
            out.append(T.Assign((T.Name(t, "local", at=at),), sel, at=at))
            sel = T.Name(t, "local", at=at)
        arms = []                               # (labels or None for default, statements)
        for c in body.get("inner", []):
            labels = []
            while c.get("kind") in ("CaseStmt", "DefaultStmt"):
                if c["kind"] == "DefaultStmt":
                    labels.append(None)
                else:
                    if len(c["inner"]) != 2:
                        raise Refused("a case range")
                    labels.append(self.constant(c["inner"][0]))
                c = c["inner"][-1]
            if labels:
                if arms and not self.ends(self.open(arms[-1][1])):
                    raise Refused("a switch with fall-through")
                arms.append((labels, [c]))
            elif not arms:
                if c.get("kind") != "DeclStmt":
                    raise Refused("a statement before the first case of a switch")
                raise Refused("a declaration before the first case of a switch")
            else:
                arms[-1][1].append(c)
        chain, default = [], ()
        for labels, stmts in arms:
            stmts = self.open(stmts)
            if stmts and stmts[-1].get("kind") == "BreakStmt":
                stmts = stmts[:-1]
            if any(self.leaves(s, "BreakStmt") for s in stmts):
                raise Refused("a break inside a switch arm")
            low = tuple(y for s in stmts for y in self.stmt(s))
            if None in labels:
                default = low                   # its other labels go there too, as every value without an arm does
                continue
            tests = [T.Cmp(again(sel), ("eq",), (T.Const(v, at=at),), at=at) for v in labels]
            chain.append((tests[0] if len(tests) == 1 else T.Logic("or_value", tuple(tests), at=at), low))
        tail = default
        for test, low in reversed(chain):
            tail = (T.If(test, low, tail, at=at),)
        return out + list(tail)

    def open(self, stmts):
        """An arm whose last statement is a block, `case 1: { ..; break; }`: the block's statements, in its place.
        Names are unique in a lowered function, so the block's scope needs no node."""
        stmts = list(stmts)
        while stmts and stmts[-1].get("kind") == "CompoundStmt":
            stmts[-1:] = [c for c in stmts[-1].get("inner", [])]
        return stmts

    def ends(self, stmts):
        return bool(stmts) and stmts[-1].get("kind") in ("BreakStmt", "ReturnStmt", "ContinueStmt")

    def constant(self, n):
        v = fold(self.ex(n)[0])
        if v is None or isinstance(v, bool):
            raise Refused("a case label that is no plain constant")
        return v

    def local(self, d):
        k, at = d.get("kind"), self.at(d)
        if k in ("TypedefDecl", "RecordDecl", "EnumDecl"):
            self.unit.top(d, False)
            return []
        if k in ("StaticAssertDecl", "EmptyDecl"):
            return []
        if k != "VarDecl":
            raise Refused("a declaration inside a function that is no variable", k or "")
        if d.get("storageClass") in ("static", "extern") or d.get("tls"):
            raise Refused("a static or extern local")
        ty = self.types.of(d)
        init = next((c for c in d.get("inner", []) if not c.get("kind", "").endswith("Attr")), None)
        if ty[0] in ("int", "bool"):
            if init is None:
                self.declare(d, ty)
                return []
            self.order(init)
            v = self.ex(init)[0]
            return [T.Assign((T.Name(self.declare(d, ty), "local", at=at),), v, at=at)]
        if ty[0] == "arr":
            if ty[1][0] not in ("int", "bool"):
                raise Refused("an array of structs or pointers")
            if init is None:
                raise Refused("a local array without an initialiser")
            if init.get("kind") != "InitListExpr" or ty[2] is None:
                raise Refused("a local array set from a string or another value")
            given = init.get("inner", [])
            if "array_filler" in init:           # clang's JSON: the filler first, then the items that are written
                given = init["array_filler"][1:]
            items = []
            self.order({"kind": "InitListExpr", "inner": given})     # C11 6.7.9p23: the items have no order among them
            for x in given:
                if x.get("kind") == "ImplicitValueInitExpr":
                    items.append(T.Const(0 if ty[1] != BOOL else False, at=at))
                else:
                    items.append(self.ex(x)[0])
            items += [T.Const(0 if ty[1] != BOOL else False, at=at) for _ in range(ty[2] - len(items))]
            made = T.Typed(T.Make("list", tuple(items), at=at), item_claim(ty[1], f"{d.get('name')}: {d['type']['qualType']}, as declared"), at=at)
            return [T.Assign((T.Name(self.declare(d, ty), "local", at=at),), made, at=at)]
        if ty[0] == "struct" and self.rec:
            lay = self.types.layout(ty[1])
            if init is None:                     # a record whose fields count as unassigned (flow1): none is read
                made = T.Assign((T.Name(self.declare(d, ty), "local", at=at),), self.zero(ty, at), at=at)
                self.blank.add(id(made))
            else:
                self.order(init)
                if init.get("kind") == "InitListExpr":
                    v = self.init_record(init, ty[1], at)
                elif "shared copy" in ACTIVE and bare(init).get("kind") != "CallExpr":
                    v = self.record_place(init)[0]
                else:
                    v = self.struct_value(init, at)
                made = T.Assign((T.Name(self.declare(d, ty), "local", at=at),), v, at=at)
            self.parts[made.targets[0].id] = self.types.leaves(ty[1])
            return [made]
        if is_ref(ty) and self.rec:
            if init is None:
                self.declare(d, ty)
                return []
            self.order(init)
            v, vty, _ = self.ex(init)
            if not is_ref(vty):
                raise Refused("a pointer set from something that is no pointer to a struct")
            return [T.Assign((T.Name(self.declare(d, ty), "local", at=at),), v, at=at)]
        if ty[0] == "struct":
            fields = self.types.fields(ty[1])
            if init is None:
                self.declare(d, ty)
                return []
            if init.get("kind") == "InitListExpr":
                vals = []
                self.order(init)
                for (f, fty), x in zip(fields, init.get("inner", [])):
                    if x.get("kind") == "ImplicitValueInitExpr":
                        vals.append(T.Const(0 if fty != BOOL else False, at=at))
                    else:
                        vals.append(self.ex(x)[0])
                if len(vals) != len(fields):
                    raise Refused("a struct initialiser that does not list its fields")
                name = self.declare(d, ty)
                return [T.Assign((T.Name(f"{name}.{f}", "local", at=at),), v, at=at) for (f, _), v in zip(fields, vals)]
            src = self.struct_ref(init)
            name = self.declare(d, ty)
            return [T.Assign((T.Name(f"{name}.{f}", "local", at=at),), T.Name(f"{src}.{f}", "local", at=at), at=at) for f, _ in fields]
        if ty[0] == "ptr":
            raise Refused("a local pointer")
        raise Refused("a type outside the subset", str(ty))

    def init_record(self, init, sname, at):
        """struct S s = {a, b, ..}: a new record. clang lists every field, the ones left out as zero."""
        lay, given = self.types.layout(sname), init.get("inner", [])
        if len(given) != len(lay) or "array_filler" in init:
            raise Refused("a struct initialiser that does not list its fields")
        items = []
        for (f, fty, cls, kind), x in zip(lay, given):
            if x.get("kind") == "ImplicitValueInitExpr":
                items.append(self.zero(fty, at))
            elif kind == "record":
                items.append(self.init_record(x, fty[1], at) if x.get("kind") == "InitListExpr" else self.struct_value(x, at))
            else:
                v, vty, _ = self.ex(x)
                if (vty[0] == "ptr") != (kind == "ref") or kind == "ref" and not is_ref(vty):
                    raise Refused("a struct initialiser of another type than its field")
                if kind == "ref":
                    self.outlives(x, "field")
                items.append(v)
        return T.Record(sname, tuple((f"{sname}.{f}", cls) for f, _, cls, _ in lay), tuple(items), at=at)

    def struct_ref(self, n):
        """The name of the struct variable that n reads whole."""
        while n.get("kind") in ("ParenExpr", "ImplicitCastExpr") and n.get("castKind") in (None, "LValueToRValue", "NoOp"):
            n = n["inner"][0]
        if n.get("kind") == "DeclRefExpr" and n["referencedDecl"]["id"] in self.names and self.kinds[n["referencedDecl"]["id"]][0] == "struct":
            return self.names[n["referencedDecl"]["id"]]
        raise Refused("a struct as a value", n.get("kind", ""))

    # ---- statements that are expressions: the side effects
    def effect(self, n):
        k, at = n.get("kind"), self.at(n)
        while k == "ParenExpr" or k == "ImplicitCastExpr" and n.get("castKind") == "ToVoid" or k == "CStyleCastExpr" and n.get("castKind") == "ToVoid":
            n = n["inner"][0]
            k = n.get("kind")
        if k == "BinaryOperator" and n["opcode"] == ",":
            return self.effect(n["inner"][0]) + self.effect(n["inner"][1])
        if k == "BinaryOperator" and n["opcode"] == "=":
            return self.assign(n)
        if k == "CompoundAssignOperator":
            return self.compound(n, n["opcode"][:-1], n["inner"][1], self.types.parse(n["computeLHSType"]["qualType"]),
                                 self.types.parse(n["computeResultType"]["qualType"]))
        if k == "UnaryOperator" and n["opcode"] in ("++", "--"):
            return self.compound(n, "+" if n["opcode"] == "++" else "-", None, None, None)
        self.order(n)
        if k == "CallExpr":
            return [T.Do(self.call(n, True)[0], at=at)]
        return [T.Do(self.ex(n)[0], at=at)]

    def assign(self, n):
        at = self.at(n)
        l, r = n["inner"]
        self.order(n, top=True)
        if self.rec and self.types.of(l)[0] == "struct":
            return self.assign_record(l, r, at)
        lv = self.lvalue(l)
        if lv[0] == "field" and lv[2][0] == "ptr":
            self.outlives(r, "field")
        if lv[0] == "struct":
            src = self.struct_ref(r)
            return [T.Assign((T.Name(f"{lv[1]}.{f}", "local", at=at),), T.Name(f"{src}.{f}", "local", at=at), at=at)
                    for f, _ in self.types.fields(lv[2][1])] if src != lv[1] else []
        v = self.ex(r)[0]
        return [T.Assign((self.target(lv, at),), v, at=at)]

    def assign_record(self, l, r, at):
        """s = t for structs: a store into every field of the record that s is, which exists already. The target is
        found first, as clang does for a struct: in `*p = f()` p is checked before f is called."""
        dst, sname = self.record_place(l)
        out, r = [], bare(r)
        if chain(dst) is None:
            t = self.temp()
            out.append(T.Assign((T.Name(t, "local", at=at),), dst, at=at))
            dst = T.Name(t, "local", at=at)
        if r.get("kind") == "CallExpr":
            src = self.call(r, False, record=True)[0]
        elif r.get("kind") in ("InitListExpr", "CompoundLiteralExpr"):
            raise Refused("a compound literal")
        elif r.get("kind") in ("ConditionalOperator", "BinaryConditionalOperator"):
            raise Refused("a conditional that gives a struct")
        else:
            src = self.record_place(r)[0]
        if chain(src) is None:
            t = self.temp()
            out.append(T.Assign((T.Name(t, "local", at=at),), src, at=at))
            src = T.Name(t, "local", at=at)
        return out + self.fieldwise(dst, src, sname, at)

    def target(self, lv, at):
        if lv[0] == "name":
            return T.Name(lv[1], "local", at=at)
        if lv[0] == "field":
            return lv[1]
        return T.Item(T.Name(lv[1], "local", at=at), lv[3], at=at)

    def compound(self, n, opc, rhs, cl, cr):
        """x op= e, x++ and x--: x = (T) ((CL) x op e), where clang names the type CL that x is converted to and the
        type of the result. The right side is evaluated first (clang's order), an index once."""
        at = self.at(n)
        self.order(n, top=True, reads_target=True)
        lv = self.lvalue(n["inner"][0])
        if lv[0] in ("struct", "rec"):
            raise Refused("a struct as a value")
        ty = lv[2]
        if ty[0] == "ptr":
            raise Refused("pointer arithmetic")
        if ty == BOOL:
            raise Refused("++, -- or op= on a _Bool")
        out = []
        if rhs is None:
            cl = cr = ty if ty[1] >= self.int[1] else self.int
            r, rty, rr = T.Const(1, at=at), cl, (1, 1)
        else:
            r, rty, rr = self.ex(rhs)
            if lv[0] in ("item", "field") and not simple(r):
                t = self.temp()
                out.append(T.Assign((T.Name(t, "local", at=at),), r, at=at))
                r = T.Name(t, "local", at=at)
        if lv[0] == "item" and not simple(lv[3]):
            t = self.temp()
            out.append(T.Assign((T.Name(t, "local", at=at),), lv[3], at=at))
            lv = (*lv[:3], T.Name(t, "local", at=at))
        if lv[0] == "field" and chain(lv[1]) is None:       # p->f op= e: p is dereferenced once, after e
            t = self.temp()
            out.append(T.Assign((T.Name(t, "local", at=at),), lv[1].e, at=at))
            lv = ("field", dataclasses.replace(lv[1], e=T.Name(t, "local", at=at)), ty)
        cur = T.Name(lv[1], "local", at=at) if lv[0] == "name" else clone(lv[1]) if lv[0] == "field" else self.item(lv[1], again(lv[3]), ty, at)
        l, lr = self.conv(cur, limits(ty), ty, cl, at)
        if rhs is not None and "no narrowing" in ACTIVE and ty[1] < self.int[1]:
            lr = limits(cl)
        v, vr = self.binary(opc, l, lr, r, rr, cr, rty, at)
        v, _ = self.conv(v, vr, cr, ty, at)
        return out + [T.Assign((self.target(lv, at),), v, at=at)]

    # ---- the order of evaluation: what C leaves open is refused
    def order(self, n, top=False, reads_target=False):
        """Refuse an expression in which a call stands beside another call or a memory read with no sequence point
        between them, and every side effect that is not the statement itself (top: n is that statement)."""
        def scan(x, root):
            """(calls, memory reads) in x."""
            k = x.get("kind")
            if k is None:
                return 0, 0
            kids = [c for c in x.get("inner", []) if isinstance(c, dict)]
            if k in ("UnaryExprOrTypeTraitExpr",):
                return 0, 0
            effect = k == "CompoundAssignOperator" or k == "BinaryOperator" and x.get("opcode") == "=" \
                or k == "UnaryOperator" and x.get("opcode") in ("++", "--")
            if effect and not root:
                raise Refused("a side effect inside an expression", x.get("opcode", ""))
            if k == "StmtExpr":
                raise Refused("a statement expression")
            if k in ("ConditionalOperator", "BinaryConditionalOperator") or k == "BinaryOperator" and x.get("opcode") in ("&&", "||", ","):
                got = [scan(c, False) for c in kids]              # sequenced: each part on its own
                return sum(g[0] for g in got), sum(g[1] for g in got)
            got = [scan(c, False) for c in kids]
            if effect:                                             # the target is stored to, not read, unless op= or ++
                t = kids[0]
                while t.get("kind") == "ParenExpr":
                    t = t["inner"][0]
                inner = [scan(c, False) for c in t.get("inner", []) if isinstance(c, dict)]
                got[0] = (sum(g[0] for g in inner), sum(g[1] for g in inner) + (1 if reads_target and t.get("kind") != "DeclRefExpr" else 0))
            calls, mem = sum(g[0] for g in got), sum(g[1] for g in got)
            for i, g in enumerate(got):
                if g[0] and (calls - g[0] or mem - g[1]):
                    raise Refused("a call beside another call or a memory read in one expression")
            if k == "CallExpr":
                calls += 1
            if k == "ArraySubscriptExpr" or k == "UnaryOperator" and x.get("opcode") == "*":
                mem += 1
            elif self.rec and (k == "MemberExpr" or k == "ImplicitCastExpr" and x.get("castKind") == "LValueToRValue"
                               and re.fullmatch(r"(const )?struct \w+", (x["type"].get("desugaredQualType") or x["type"]["qualType"]).strip())):
                mem += 1                                           # a field, or a whole struct, is read from memory
            return calls, mem
        scan(n, top)

    # ---- expressions: (tree, type, (lo, hi))
    def cond(self, n):
        """n as a condition: a bool of the tree."""
        k, at = n.get("kind"), self.at(n)
        if k == "ParenExpr":
            return self.cond(n["inner"][0])
        if k == "BinaryOperator" and n["opcode"] in COMPARE:
            return self.compare(n)
        if k == "BinaryOperator" and n["opcode"] in ("&&", "||"):
            return T.Logic("and_value" if n["opcode"] == "&&" else "or_value", (self.cond(n["inner"][0]), self.cond(n["inner"][1])), at=at)
        if k == "UnaryOperator" and n["opcode"] == "!":
            c = self.cond(n["inner"][0])
            return T.Const(not c.v, at=at) if isinstance(c, T.Const) else T.Un("not", c, at=at)
        if k in ("ImplicitCastExpr", "CStyleCastExpr") and n.get("castKind") == "IntegralToBoolean":
            if "bool as int" in ACTIVE:
                return self.ex(n["inner"][0])[0]
            return self.cond(n["inner"][0])
        t, ty, _ = self.ex(n)
        if ty[0] == "ptr":
            return T.Cmp(t, ("notsame",), (T.Const(None, at=at),), at=at)
        return t if ty == BOOL else self.nonzero(t, at)

    def nonzero(self, t, at):
        if isinstance(t, T.Const):
            return T.Const(t.v != 0, at=at)
        if isinstance(t, T.Prim) and t.op == "int":
            return t.args[0]
        return T.Cmp(t, ("ne",), (T.Const(0, at=at),), at=at)

    def compare(self, n):
        at = self.at(n)
        l, r = n["inner"]
        if "unsigned compare" in ACTIVE:
            l, r = (self.undo_unsigned(x) for x in (l, r))
        (a, aty, _), (b, bty, _) = self.ex(l), self.ex(r)
        if is_ref(aty) and is_ref(bty):
            if n["opcode"] not in ("==", "!="):
                raise Refused("an ordered comparison of pointers")
            return T.Cmp(a, ("same" if n["opcode"] == "==" else "notsame",), (b,), at=at)
        if aty[0] not in ("int", "bool") or bty[0] not in ("int", "bool"):
            raise Refused("a comparison of pointers")
        return T.Cmp(a, (COMPARE[n["opcode"]],), (b,), at=at)

    def undo_unsigned(self, x):
        """The planted fault: an operand converted to an unsigned type for a comparison is taken as it was."""
        if x.get("kind") == "ImplicitCastExpr" and x.get("castKind") == "IntegralCast":
            to, frm = self.types.of(x), self.types.of(x["inner"][0])
            if to[0] == "int" and not to[2] and frm[0] == "int" and frm[2]:
                return x["inner"][0]
        return x

    def as_int(self, c, at):
        if isinstance(c, T.Const):
            return T.Const(int(c.v), at=at)
        return T.Prim("int", (c,), at=at)

    def ex(self, n):
        k, at = n.get("kind"), self.at(n)
        if k in ("ParenExpr", "ConstantExpr"):
            return self.ex(n["inner"][0])
        if k == "IntegerLiteral":
            v = int(n["value"])
            return T.Const(v, at=at), self.types.of(n), (v, v)
        if k == "CharacterLiteral":
            v = int(n["value"])
            return T.Const(v, at=at), self.types.of(n), (v, v)
        if k in ("FloatingLiteral", "ImaginaryLiteral"):
            raise Refused("floating point")
        if k == "StringLiteral":
            raise Refused("a string literal")
        if k in ("ImplicitCastExpr", "CStyleCastExpr"):
            return self.cast(n)
        if k == "DeclRefExpr":
            d = n["referencedDecl"]
            if d.get("kind") == "EnumConstantDecl":
                v = self.unit.enum_values.get(d["id"])
                if v is None:
                    raise Refused("an enum that is not defined here")
                return T.Const(v, at=at), self.types.of(n), (v, v)
            raise Refused("a pointer or array as a value" if self.types.of(n)[0] in ("ptr", "arr") else "a name used as no value", d.get("kind", ""))
        if k == "BinaryOperator":
            return self.binop(n)
        if k == "UnaryOperator":
            return self.unary(n)
        if k in ("ConditionalOperator",):
            c, a, b = n["inner"]
            ty = self.types.of(n)
            if ty[0] not in ("int", "bool") and not (self.rec and is_ref(ty)):
                raise Refused("a conditional that gives a struct" if self.rec and ty[0] == "struct" else "a conditional that gives no integer")
            (x, _, xr), (y, _, yr) = self.ex(a), self.ex(b)
            return T.Choose(self.cond(c), x, y, at=at), ty, (min(xr[0], yr[0]), max(xr[1], yr[1]))
        if k == "CallExpr":
            return self.call(n, False)
        if k == "UnaryExprOrTypeTraitExpr":
            if n.get("name") != "sizeof":
                raise Refused("alignof or another type trait")
            ty = self.types.parse(n["argType"]["qualType"]) if "argType" in n else self.types.of(n["inner"][0])
            v = self.types.sizeof(ty)
            return T.Const(v, at=at), self.types.of(n), (v, v)
        if k in ("CompoundAssignOperator",):
            raise Refused("a side effect inside an expression", n.get("opcode", ""))
        if k in ("ArraySubscriptExpr", "MemberExpr"):
            raise Refused("an array item or a field used as no value")
        if k == "StmtExpr":
            raise Refused("a statement expression")
        if k == "CompoundLiteralExpr":
            raise Refused("a compound literal")
        if k == "InitListExpr":
            raise Refused("an initialiser list as a value")
        if k == "VAArgExpr":
            raise Refused("varargs")
        if k == "BinaryConditionalOperator":
            raise Refused("a ?: without a middle operand")
        raise Refused("an expression outside the subset", k or "")

    def cast(self, n):
        ck, at, x = n.get("castKind"), self.at(n), n["inner"][0]
        if ck == "LValueToRValue":
            got = self.constant_global(x, at)
            if got is not None:
                return got
            lv = self.lvalue(x)
            if lv[0] in ("struct", "rec"):
                raise Refused("a struct as a value")
            ty = lv[2]
            if ty[0] == "ptr":
                return (T.Name(lv[1], "local", at=at) if lv[0] == "name" else lv[1]), ty, (0, 0)
            if lv[0] == "field":
                return lv[1], ty, limits(ty)
            return (T.Name(lv[1], "local", at=at) if lv[0] == "name" else self.item(lv[1], lv[3], ty, at)), ty, limits(ty)
        if ck == "NoOp":
            return self.ex(x)
        if ck == "IntegralCast":
            to = self.types.of(n)
            t, frm, rng = self.ex(x)
            if frm[0] not in ("int", "bool") or to[0] != "int":
                raise Refused("a cast outside the integers")
            t, rng = self.conv(t, rng, frm, to, at)
            return t, to, rng
        if ck == "IntegralToBoolean":
            return self.cond(n), BOOL, (0, 1)
        if ck == "BitCast" and self.rec and bare(x).get("castKind") == "NullToPointer" and is_ref(self.types.of(n)):
            return T.Const(None, at=at), self.types.of(n), (0, 0)          # NULL, spelled ((void *) 0)
        if ck == "BitCast" and self.rec and self.void_pointer(n, x):
            raise Refused("a void pointer")
        if ck in ("BitCast", "LValueBitCast", "AddressSpaceConversion"):
            raise Refused("a cast between pointer types")
        if ck == "NullToPointer" and self.rec and is_ref(self.types.of(n)):
            return T.Const(None, at=at), self.types.of(n), (0, 0)
        if ck == "PointerToBoolean" and self.rec:
            t, ty, _ = self.ex(x)
            if is_ref(ty):
                return T.Cmp(t, ("notsame",), (T.Const(None, at=at),), at=at), BOOL, (0, 1)
        if ck in ("NullToPointer",):
            raise Refused("a null pointer constant")
        if ck in ("PointerToIntegral", "IntegralToPointer", "PointerToBoolean"):
            raise Refused("a cast between a pointer and an integer")
        if ck in ("IntegralToFloating", "FloatingToIntegral", "FloatingCast", "FloatingToBoolean", "IntegralToFixedPoint") or "Floating" in (ck or "") or "Complex" in (ck or ""):
            raise Refused("floating point")
        if ck in ("ArrayToPointerDecay", "FunctionToPointerDecay", "BuiltinFnToFnPtr"):
            raise Refused("a pointer or array as a value")
        if ck == "ToVoid":
            raise Refused("a value cast to void inside an expression")
        raise Refused("a cast outside the subset", ck or "")

    def void_pointer(self, n, x):
        """Is this cast between pointer types one to or from `void *`?"""
        return any(re.fullmatch(r"(const\s+)?void\s*\*.*", (y["type"].get("desugaredQualType") or y["type"]["qualType"]).strip()) for y in (n, x))

    def item(self, name, index, ty, at):
        """A read of an array item. Its type is the array's declared item type (Function.claims for a parameter,
        a Typed node at a local array's initialiser)."""
        return T.Item(T.Name(name, "local", at=at), index, at=at)

    def constant_global(self, x, at):
        """A file-level `const` integer with a constant initialiser, read: its value."""
        while x.get("kind") == "ParenExpr":
            x = x["inner"][0]
        if x.get("kind") != "DeclRefExpr" or x["referencedDecl"]["id"] not in self.unit.globals:
            return None
        g = self.unit.globals[x["referencedDecl"]["id"]]
        init = [c for c in g.get("inner", []) if not c.get("kind", "").endswith("Attr")]
        if "const" not in g["type"]["qualType"].split() or len(init) != 1:
            return None
        ty = self.types.of(g)
        v = const_value(init[0], self.unit.enum_values)
        if ty[0] != "int" or v is None or not limits(ty)[0] <= v <= limits(ty)[1]:
            return None
        return T.Const(v, at=at), ty, (v, v)

    def conv(self, t, rng, frm, to, at):
        """The value conversion frm -> to between integer types and _Bool."""
        if to == BOOL:
            return (t, rng) if frm == BOOL else (self.nonzero(t, at), (0, 1))
        if frm == BOOL:
            t, rng = self.as_int(t, at), (0, 1)
        lo, hi = limits(to)
        if lo <= rng[0] and rng[1] <= hi:
            return t, rng
        if "no narrowing" in ACTIVE and to[2]:
            return t, rng
        if isinstance(t, T.Const):
            v = wrap(t.v, to[1], to[2])
            return T.Const(v, at=at), (v, v)
        return Wrap(to[1], to[2], t, at=at), (lo, hi)

    def lvalue(self, n):
        """("name", tree name, type) | ("item", array name, item type, index tree) | ("struct", name, type)."""
        k = n.get("kind")
        if k == "ParenExpr":
            return self.lvalue(n["inner"][0])
        if k == "DeclRefExpr":
            d = n["referencedDecl"]
            if d["id"] not in self.names:
                if d.get("kind") in ("VarDecl",):
                    raise Refused("a global variable")
                raise Refused("a name used as no value", d.get("kind", ""))
            ty = self.kinds[d["id"]]
            if ty[0] in ("int", "bool") or self.rec and is_ref(ty):
                return "name", self.names[d["id"]], ty
            if ty[0] == "struct" and self.rec:
                return "rec", T.Name(self.names[d["id"]], "local", at=self.at(n)), ty
            if ty[0] == "struct":
                return "struct", self.names[d["id"]], ty
            raise Refused("a pointer or array as a value")
        if k == "MemberExpr" and self.rec:
            return self.member(n)
        if k == "UnaryOperator" and n.get("opcode") == "*" and self.rec and self.types.of(n)[0] == "struct":
            p, pty, _ = self.ex(n["inner"][0])
            return "rec", (p if "no nil" in ACTIVE else T.NonNil(p, at=self.at(n))), pty[1]
        if k == "MemberExpr":
            if n.get("isArrow"):
                raise Refused("a pointer to a struct")
            base = self.lvalue(n["inner"][0])
            if base[0] != "struct":
                raise Refused("a field of something that is no struct variable")
            fty = dict(self.types.fields(base[2][1])).get(n.get("name"))
            if fty is None:
                raise Refused("a field of something that is no struct variable")
            return "name", f"{base[1]}.{n['name']}", fty
        if k == "ArraySubscriptExpr":
            a, i = n["inner"]
            if self.types.of(a)[0] not in ("ptr", "arr"):
                a, i = i, a
            name, item = self.array(a)
            t, ity, _ = self.ex(i)
            if ity[0] not in ("int", "bool"):
                raise Refused("an index that is no integer")
            if ity == BOOL:
                t = self.as_int(t, self.at(i))
            return "item", name, item, t
        if k == "UnaryOperator" and n.get("opcode") == "*":
            name, item = self.array(n["inner"][0])
            return "item", name, item, T.Const(0, at=self.at(n))
        if k in ("CompoundLiteralExpr",):
            raise Refused("a compound literal")
        if k == "StringLiteral":
            raise Refused("a string literal")
        raise Refused("an assignment to something that is no variable, field or array item", k or "")

    def array(self, n):
        """(name, item type) of the array that a pointer expression is: a parameter, or a local array that decays.
        Anything else is pointer arithmetic."""
        k = n.get("kind")
        if k == "ParenExpr":
            return self.array(n["inner"][0])
        if k == "ImplicitCastExpr" and n.get("castKind") in ("LValueToRValue", "ArrayToPointerDecay", "NoOp"):
            return self.array(n["inner"][0])
        if k == "DeclRefExpr":
            d = n["referencedDecl"]
            if d["id"] not in self.names:
                raise Refused("a global variable" if d.get("kind") == "VarDecl" else "a function used as a value")
            ty = self.kinds[d["id"]]
            if self.rec and is_ref(ty):
                raise Refused("a pointer to a struct used as an array")
            if ty[0] in ("ptr", "arr"):
                return self.names[d["id"]], self.pointee(ty)
            raise Refused("pointer arithmetic")
        if k in ("ImplicitCastExpr", "CStyleCastExpr"):
            ck = n.get("castKind")
            if ck == "BitCast":
                raise Refused("a void pointer" if self.rec and self.void_pointer(n, n["inner"][0]) else "a cast between pointer types")
            if ck == "NullToPointer":
                raise Refused("a null pointer constant")
            if ck == "IntegralToPointer":
                raise Refused("a cast between a pointer and an integer")
            raise Refused("pointer arithmetic", ck or "")
        if k == "StringLiteral":
            raise Refused("a string literal")
        if k == "UnaryOperator" and n.get("opcode") == "&":
            raise Refused("the address of a field" if self.rec and bare(n["inner"][0]).get("kind") == "MemberExpr" else "the address of a variable")
        if k == "MemberExpr":
            raise Refused("a pointer to a struct" if n.get("isArrow") and not self.rec else "an array or pointer inside a struct")
        if k == "ArraySubscriptExpr":
            raise Refused("an array of arrays")
        if k == "CallExpr":
            raise Refused("a pointer as a result")
        raise Refused("pointer arithmetic", k or "")

    def call(self, n, statement, record=False):
        """record: the call stands where a struct value is taken whole (an initialiser, an assignment, a result, an
        argument)."""
        at = self.at(n)
        f = n["inner"][0]
        while f.get("kind") in ("ParenExpr", "ImplicitCastExpr"):
            if f.get("castKind") == "BuiltinFnToFnPtr":
                name = f["inner"][0].get("referencedDecl", {}).get("name")
                if name == "__builtin_expect" and len(n["inner"]) == 3:
                    return self.ex(n["inner"][1])
                raise Refused("a call of a builtin", name or "")
            f = f["inner"][0]
        if f.get("kind") != "DeclRefExpr" or f["referencedDecl"].get("kind") != "FunctionDecl":
            raise Refused("a call through a function pointer")
        name = f["referencedDecl"]["name"]
        decl = self.unit.decls.get(name)
        if name.lstrip("_") in ("setjmp", "sigsetjmp", "longjmp", "siglongjmp", "vfork") \
                or decl is not None and any(c.get("kind") == "ReturnsTwiceAttr" for c in decl.get("inner", [])):
            raise Refused("setjmp or longjmp", name)      # control leaves or enters a function by no path of the tree
        if decl is not None and decl.get("variadic") or "..." in f["type"]["qualType"]:
            raise Refused("a call of a variadic function")
        ty = self.types.of(n)
        if ty[0] not in ("int", "bool", "void") and not (self.rec and (is_ref(ty) or ty[0] == "struct")):
            raise Refused("a void pointer" if self.rec and ty == ("ptr", VOID) else "a call that gives a struct or a pointer")
        if ty[0] == "struct" and not record and not statement:
            raise Refused("a struct as a value", "CallExpr")
        if ty == VOID and not statement:
            raise Refused("a void call used as a value")
        args, late = [], None
        for i, a in enumerate(n["inner"][1:]):
            aty = self.types.of(a)
            if aty[0] in ("int", "bool"):
                args.append(self.ex(a)[0])
            elif self.rec and is_ref(aty):
                args.append(self.ex(a)[0])
                self.passed(a, name, i)
            elif aty[0] in ("ptr", "arr"):
                args.append(T.Name(self.array(a)[0], "local", at=at))
            elif self.rec and aty[0] == "struct":
                if "by reference" in ACTIVE and bare(a).get("kind") != "CallExpr":
                    args.append(self.record_place(a)[0])
                else:
                    args.append(self.struct_value(a, at))
                if any(isinstance(x, T.NonNil) for x in T.walk(args[-1])) and late is None:
                    late = i                     # clang loads `*p` when the call is made, after the arguments that follow
                    continue
            else:
                raise Refused("a struct passed to a call")
            if late is not None and not safe(args[-1]):
                raise Refused("a struct argument read through a pointer before an argument that can fail")
        if ty[0] in ("ptr", "struct"):
            claim = ref_claim(f"{name}() gives {n['type']['qualType']}, as declared")
        else:
            claim = None if ty == VOID else (Y.Ty("bool" if ty == BOOL else "int"), (("declared", f"{name}() gives {n['type']['qualType']}, as declared"),))
        return T.Call(name, tuple(args), f"a call of {name}", f"{name}()", claim=claim, at=at), ty, limits(ty) if ty[0] in ("int", "bool") else (0, 0)

    def unary(self, n):
        op, at, x = n["opcode"], self.at(n), n["inner"][0]
        if op in ("++", "--"):
            raise Refused("a side effect inside an expression", op)
        if op == "&" and self.rec:
            return self.address(x, at)
        if op == "&":
            raise Refused("the address of a variable")
        if op == "*":
            raise Refused("an array item or a field used as no value")
        if op == "__extension__":
            return self.ex(x)
        if op == "!":
            return self.as_int(self.cond(n), at), self.int, (0, 1)
        ty = self.types.of(n)
        if ty[0] != "int":
            raise Refused("floating point" if op in "+-" else "an expression outside the subset", op)
        t, _, (a, b) = self.ex(x)
        if op == "+":
            return t, ty, (a, b)
        lo, hi = limits(ty)
        if op == "-":
            if isinstance(t, T.Const) and lo <= -t.v <= hi:
                return T.Const(-t.v, at=at), ty, (-t.v, -t.v)
            return self.result_of(T.Un("neg", t, at=at), (-b, -a), ty, at)
        if op == "~":
            if ty[2]:
                return T.Un("inv", t, at=at), ty, (-b - 1, -a - 1)
            return Wrap(ty[1], False, T.Un("inv", t, at=at), at=at), ty, (hi - b, hi - a)
        raise Refused("an expression outside the subset", op)

    def result_of(self, t, rng, ty, at, kind="overflow"):
        """An arithmetic result at type ty: as it is where its interval fits; else an obligation if signed (UB), and
        a reduction if unsigned (defined)."""
        lo, hi = limits(ty)
        if lo <= rng[0] and rng[1] <= hi:
            return t, ty, rng
        rng = (max(lo, rng[0]), min(hi, rng[1]))
        if ty[2] and "overflow as wrap" not in ACTIVE:
            return Fits(ty[1], True, t, kind, at=at), ty, rng
        return Wrap(ty[1], ty[2], t, at=at), ty, (lo, hi)

    def binop(self, n):
        op, at = n["opcode"], self.at(n)
        l, r = n["inner"]
        if op in COMPARE:
            return self.as_int(self.compare(n), at), self.int, (0, 1)
        if op in ("&&", "||"):
            return self.as_int(self.cond(n), at), self.int, (0, 1)
        if op == ",":
            raise Refused("a comma inside an expression")
        if op == "=" or op.endswith("=") and op not in COMPARE:
            raise Refused("a side effect inside an expression", op)
        ty = self.types.of(n)
        if ty[0] != "int":
            raise Refused("pointer arithmetic" if ty[0] in ("ptr", "arr") else "floating point" if ty[0] != "bool" else "an expression outside the subset", op)
        (a, aty, ar), (b, bty, br) = self.ex(l), self.ex(r)
        if aty[0] != "int" or bty[0] != "int":
            raise Refused("pointer arithmetic")
        t, rng = self.binary(op, a, ar, b, br, ty, bty, at)
        if "no promotion" in ACTIVE and op in ARITH:
            src = [self.promoted_from(x) for x in (l, r)]
            if src[0] is not None and src[0] == src[1]:
                return Wrap(src[0][1], src[0][2], T.Op(ARITH[op], a, b, at=at), at=at), ty, limits(src[0])
        return t, ty, rng

    def promoted_from(self, x):
        while x.get("kind") == "ParenExpr":
            x = x["inner"][0]
        if x.get("kind") == "ImplicitCastExpr" and x.get("castKind") == "IntegralCast":
            frm = self.types.of(x["inner"][0])
            if frm[0] == "int" and frm[1] < self.int[1]:
                return frm
        return None

    def binary(self, op, a, ar, b, br, ty, bty, at):
        """a op b at the type ty that clang gives the operator (for a shift: the promoted left operand; bty is the
        count's own type). Returns (tree, interval)."""
        lo, hi = limits(ty)
        bits, signed = ty[1], ty[2]
        if op in ("+", "-", "*"):
            if op == "+":
                rng = (ar[0] + br[0], ar[1] + br[1])
            elif op == "-":
                rng = (ar[0] - br[1], ar[1] - br[0])
            else:
                ps = [x * y for x in ar for y in br]
                rng = (min(ps), max(ps))
            t, _, rng = self.result_of(T.Op(ARITH[op], a, b, at=at), rng, ty, at)
            return t, rng
        if op in ("&", "|", "^"):
            if ar[0] >= 0 and br[0] >= 0:
                rng = (0, min(ar[1], br[1])) if op == "&" else (0, (1 << max(ar[1], br[1]).bit_length()) - 1)
            elif op == "&" and (ar[0] >= 0 or br[0] >= 0):
                rng = (0, ar[1] if ar[0] >= 0 else br[1])
            else:
                rng = (lo, hi)
            return T.Op(ARITH[op], a, b, at=at), rng
        if op in ("/", "%"):
            return self.divide(op, a, ar, b, br, ty, at)
        if op in ("<<", ">>"):
            n = b
            c, d = br
            if not (0 <= c and d < bits):
                if "shift bound" in ACTIVE:           # the fault: a count equal to the width is let through
                    n = T.Choose(T.Cmp(b, ("eq",), (T.Const(bits, at=at),), at=at), T.Const(bits, at=at),
                                 Fits(log2(bits), False, again(b) if simple(b) else b, "shift", at=at), at=at)
                else:
                    n = Fits(log2(bits), False, b, "shift", at=at)
                c, d = max(c, 0), min(d, bits - 1)
                if c > d:                              # the count is never in range: the obligation always fails
                    c, d = 0, bits - 1
            if op == ">>":
                rng = (ar[0] >> d, ar[1] >> c) if ar[0] >= 0 else (ar[0], max(ar[1], -1))
                return T.Op("ashr", a, n, at=at), rng
            if not signed:
                rng = (ar[0] << c, ar[1] << d)
                t, _, rng = self.result_of(T.Op("shl", a, n, at=at), rng, ty, at)
                return t, rng
            t = T.Op("shl", a, n, at=at)          # one obligation after both operands, as clang checks: the result
            top = max(ar[1], 0) << d              # is in [0, max]. That says both "x is not negative" and "x * 2^n
            if ar[0] < 0 or top > hi:             # is representable"
                t = Fits(bits - 1, False, t, "shift", at=at)
            return t, (max(ar[0], 0) << c, min(top, hi))
        raise Refused("an expression outside the subset", op)

    def divide(self, op, l, lr, r, rr, ty, at):
        lo, hi = limits(ty)
        name = "truncdiv" if op == "/" else "truncmod"
        if op == "%" and "floor mod" in ACTIVE:
            name = "floormod"
        m = max(abs(lr[0]), abs(lr[1]))
        if op == "/":
            rng = (0, lr[1]) if lr[0] >= 0 and rr[0] >= 0 else (max(-m, lo), min(m, hi))
        else:
            bound = min(m, max(max(abs(rr[0]), abs(rr[1])) - 1, 0))
            rng = (-bound if lr[0] < 0 else 0, bound if lr[1] > 0 else 0)
        risky = ty[2] and lr[0] <= lo and rr[0] <= -1 <= rr[1] and "least over -1" not in ACTIVE
        if not risky:
            return T.Op(name, l, r, at=at), rng
        first = None                             # l / -1 is -l, which must fit; so the least value over -1 is an obligation
        if not simple(l):
            t = self.temp()
            first = T.Cmp(T.Walrus(t, l, at=at), ("eq",), (T.Name(t, "local", at=at),), at=at)      # l, once, before r
            l = T.Name(t, "local", at=at)
        if not simple(r):
            t = self.temp()
            test = T.Cmp(T.Walrus(t, r, at=at), ("eq",), (T.Const(-1, at=at),), at=at)
            r = T.Name(t, "local", at=at)
        else:
            test = T.Cmp(again(r), ("eq",), (T.Const(-1, at=at),), at=at)
        if first is not None:
            test = T.Logic("and_value", (first, test), at=at)
        neg = Fits(ty[1], True, T.Un("neg", again(l), at=at), "overflow", at=at)
        if op == "%":
            neg = T.Op("mul", neg, T.Const(0, at=at), at=at)
        return T.Choose(test, neg, T.Op(name, l, r, at=at), at=at), rng


def fold(t):
    """The value of a tree of constants, or None."""
    if isinstance(t, T.Const):
        return t.v
    if isinstance(t, (Wrap, Fits)):
        v = fold(t.e)
        if v is None:
            return None
        if isinstance(t, Wrap):
            return wrap(v, t.bits, t.signed)
        lo, hi = limits(("int", t.bits, t.signed))
        return v if lo <= v <= hi else None
    if isinstance(t, T.Un) and t.op in ("neg", "inv"):
        v = fold(t.e)
        return None if v is None else -v if t.op == "neg" else ~v
    if isinstance(t, T.Prim) and t.op == "int":
        v = fold(t.args[0])
        return None if v is None else int(v)
    if isinstance(t, T.Op) and t.op in ("add", "sub", "mul", "bitand", "bitor", "bitxor", "shl", "ashr"):
        a, b = fold(t.l), fold(t.r)
        if a is None or b is None or t.op in ("shl", "ashr") and not 0 <= b < 64:
            return None
        return {"add": a + b, "sub": a - b, "mul": a * b, "bitand": a & b, "bitor": a | b, "bitxor": a ^ b,
                "shl": a << b if t.op == "shl" else 0, "ashr": a >> b if t.op == "ashr" else 0}[t.op]
    return None


def functions(unit):
    """[(name, clang's FunctionDecl, tree or None, (reason, detail) or None)] of every function that the file defines."""
    return [(d.get("name"), d, *lowered(unit, d)) for d in unit.functions]


def lowered(unit, d):
    """(tree, None) or (None, (reason, detail)) for one function; None while it is being lowered (a call of itself, or
    of a function that calls it). First as it always was; what that refuses, with structs as records. The reason
    given for a function that both passes refuse is the second's: what the subset still lacks."""
    done = unit.__dict__.setdefault("lowered", {})
    if d["id"] not in done:
        done[d["id"]] = None
        try:
            got = (Lowering(unit).function(d), None)
        except Refused:
            try:
                got = (Lowering(unit, records=True).function(d), None)
            except Refused as r:
                got = (None, (r.reason, r.detail))
        done[d["id"]] = got
    return done[d["id"]]
