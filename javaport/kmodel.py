"""The declarations of a set of Kotlin files, from the PSI trees of jvm/KtDump.java, and what a name means in them.

The reader only parses, so this is all that is known of types and calls. Where a name can mean two things, or something that
is not among these files, the answer is that it is not known; it is never a guess. javaport/kmust.py lowers functions with it.
"""
from dataclasses import dataclass

from .klower import comps, first, int_literal, kids, leaf, text

NUMBERS = {"Byte", "Short", "Int", "Long"}
UNDER = NUMBERS                       # what a type with a condition may be a value class of
RANGE_OF = {"Byte": (-2**7, 2**7 - 1), "Short": (-2**15, 2**15 - 1), "Int": (-2**31, 2**31 - 1), "Long": (-2**63, 2**63 - 1)}
ARRAYS = {"IntArray": "Int", "LongArray": "Long", "ShortArray": "Short", "ByteArray": "Byte", "CharArray": "Char", "BooleanArray": "Boolean"}
LISTS = {"List", "MutableList", "Array"}
PLAIN = NUMBERS | {"Boolean", "Char", "String", "Unit", "Nothing", "Any"} | set(ARRAYS)

# Star imports that bring in no function or property that could stand for one of the standard library's by the same name
HARMLESS = ("kotlin.", "java.util.")


@dataclass(frozen=True)
class Ty:
    """A static type. n: the name of a Kotlin type, or `class` for a class of these files (c). a: the item of a list."""
    n: str
    opt: bool = False
    c: object = None
    a: object = None

    def sure(self):
        return Ty(self.n, False, self.c, self.a) if self.opt else self

    def maybe(self):
        return self if self.opt else Ty(self.n, True, self.c, self.a)


def number(t):
    return t is not None and t.n in NUMBERS


def rattle(t):
    """Is t itself a type with a condition?"""
    return t is not None and t.c is not None and t.c.conds is not None


def mentions(t):
    return t is not None and (rattle(t) or mentions(t.a))


def shown(t):
    if t is None:
        return "a value of unknown type"
    name = t.c.name if t.c is not None else t.n + (f"<{shown(t.a)}>" if t.a is not None else "")
    return name + ("?" if t.opt else "")


def place(n):
    return tuple(n["@"][:2]) if "@" in n else (0, 0)


def identifier(n):
    return leaf(first(n, "IDENTIFIER"))


def simple(n):
    """The name of a REFERENCE_EXPRESSION, or None."""
    if n is not None and n["t"] == "REFERENCE_EXPRESSION":
        return identifier(n)
    return None


def dotted(n):
    """`a.b.c` as a tuple of names, or None if it is anything else."""
    if n["t"] == "REFERENCE_EXPRESSION":
        return (simple(n),) if simple(n) else None
    if n["t"] == "DOT_QUALIFIED_EXPRESSION":
        left, right = dotted(comps(n)[0]), simple(comps(n)[-1])
        return (*left, right) if left and right else None
    return None


def modifiers(n):
    """(keywords, annotation names) of a declaration."""
    words, notes = set(), []
    m = first(n, "MODIFIER_LIST")
    for c in kids(m) if m else ():
        if c["t"] in ("ANNOTATION_ENTRY", "ANNOTATION"):
            todo = [c]
            while todo:
                x = todo.pop()
                if x["t"] == "USER_TYPE":
                    notes.append(identifier(first(x, "REFERENCE_EXPRESSION")))
                else:
                    todo += comps(x)
        else:
            words.add(c.get("x"))
    return words, notes


def after(n, token):
    """The child that follows the leaf of this type, or None."""
    k = kids(n)
    for i, c in enumerate(k):
        if c["t"] == token and i + 1 < len(k):
            return k[i + 1]
    return None


class Decl:
    def __init__(self, kind, name, node, file, owner):
        self.kind, self.name, self.node, self.file, self.owner = kind, name, node, file, owner
        self.words, self.notes = modifiers(node)
        self.line, self.col = place(node)
        self.trust, self.safe = "", False

    @property
    def path(self):
        """The names from the package down, as a person reads it."""
        return f"{self.owner.path}.{self.name}" if self.owner is not None else self.name

    @property
    def fqn(self):
        return f"{self.file.pkg}.{self.path}" if self.file.pkg else self.path


class Fun(Decl):
    def __init__(self, name, node, file, owner):
        super().__init__("fun", name, node, file, owner)
        self.receiver, self.ret, self.body, self.expr, seen, colon = None, None, None, None, False, False
        for c in kids(node):
            if c["t"] == "IDENTIFIER":
                seen = True
            elif c["t"] == "TYPE_REFERENCE":
                if seen:
                    self.ret = c
                else:
                    self.receiver = c
            elif c["t"] == "BLOCK":
                self.body = c
        self.expr = after(node, "EQ")
        plist = first(node, "VALUE_PARAMETER_LIST")
        self.params = [param(p) for p in comps(plist) if p["t"] == "VALUE_PARAMETER"] if plist else []
        self.generic = first(node, "TYPE_PARAMETER_LIST") is not None


def param(p):
    """(name, type reference, default, is vararg) of a VALUE_PARAMETER."""
    return identifier(p), first(p, "TYPE_REFERENCE"), after(p, "EQ"), "vararg" in modifiers(p)[0]


class Prop(Decl):
    def __init__(self, name, node, file, owner, ctor=False):
        super().__init__("prop", name, node, file, owner)
        self.ctor = ctor                                    # a `val` or `var` of a primary constructor
        self.type = first(node, "TYPE_REFERENCE")
        self.var = any(c["t"] == "var" for c in kids(node))
        self.init = None if ctor else after(node, "EQ")
        self.delegate = first(node, "PROPERTY_DELEGATE")
        self.getter, self.setter = None, None
        for a in comps(node):
            if a["t"] == "PROPERTY_ACCESSOR":
                if any(c["t"] == "get" for c in kids(a)):
                    self.getter = a
                else:
                    self.setter = a
        self.const = "const" in self.words


class Cls(Decl):
    def __init__(self, ckind, name, node, file, owner):
        super().__init__("class", name, node, file, owner)
        self.ckind = ckind                                   # class, interface, object, enum
        self.members = {}                                    # name -> [Decl]
        self.companion, self.entries, self.inits, self.seconds, self.ctor = None, [], [], [], []
        self.supers, self.supercall = [], False              # the names of the supertypes; is a constructor of one called?
        self.conds, self.under, self.prop = None, None, None

    def all(self):
        return [d for ds in self.members.values() for d in ds]


class File:
    def __init__(self, path, tree, comments):
        self.path, self.tree, self.comments = path, tree, comments
        self.pkg = ""
        self.imports, self.stars = {}, []                    # local name -> the names of an import; the packages of the star ones
        self.aliases = []                                    # (line, col, the imported names, the alias)
        self.decls = []
        for c in comps(tree):
            if c["t"] == "PACKAGE_DIRECTIVE":
                x = [y for y in comps(c)]
                self.pkg = ".".join(dotted(x[0]) or ()) if x else ""
            elif c["t"] == "IMPORT_LIST":
                for d in comps(c):
                    self.one_import(d)

    def one_import(self, d):
        parts = [y for y in comps(d) if y["t"] in ("DOT_QUALIFIED_EXPRESSION", "REFERENCE_EXPRESSION")]
        names = dotted(parts[0]) if parts else None
        if not names:
            return
        if any(c["t"] == "MUL" for c in kids(d)):
            self.stars.append(".".join(names))
            return
        alias = first(d, "IMPORT_ALIAS")
        if alias is not None:
            self.aliases.append((*place(d), names, identifier(alias)))
        self.imports[identifier(alias) if alias is not None else names[-1]] = names


class Project:
    def __init__(self, files):
        """files: [(path, tree, comments)]."""
        self.files = [File(*f) for f in files]
        self.top = {}                                        # (package, name) -> [Decl]
        self.classes, self.all = [], []
        for f in self.files:
            for c in comps(f.tree):
                d = self.declare(c, f, None)
                for x in d:
                    f.decls.append(x)
                    self.top.setdefault((f.pkg, x.name), []).append(x)
        self.packages = {f.pkg for f in self.files}

    def declare(self, n, f, owner):
        t = n["t"]
        if t == "FUNCTION":
            d = Fun(identifier(n) or "<anonymous>", n, f, owner)
        elif t == "PROPERTY":
            d = Prop(identifier(n) or "<anonymous>", n, f, owner)
        elif t == "TYPEALIAS":
            d = Decl("typealias", identifier(n), n, f, owner)
        elif t in ("CLASS", "OBJECT_DECLARATION"):
            d = self.declare_class(n, f, owner)
        else:
            return []
        self.all.append(d)
        return [d]

    def declare_class(self, n, f, owner):
        words = modifiers(n)[0]
        ckind = "object" if n["t"] == "OBJECT_DECLARATION" else "interface" if any(c["t"] == "interface" for c in kids(n)) else \
            "enum" if "enum" in words else "class"
        c = Cls(ckind, identifier(n) or "Companion", n, f, owner)
        self.classes.append(c)

        def add(d):
            c.members.setdefault(d.name, []).append(d)
        pc = first(n, "PRIMARY_CONSTRUCTOR")
        plist = first(pc, "VALUE_PARAMETER_LIST") if pc is not None else None
        for p in comps(plist) if plist is not None else ():
            if p["t"] != "VALUE_PARAMETER":
                continue
            c.ctor.append((*param(p), p))
            if any(x["t"] in ("val", "var") for x in kids(p)):
                d = Prop(identifier(p), p, f, c, ctor=True)
                add(d)
                self.all.append(d)
        supers = first(n, "SUPER_TYPE_LIST")
        for s in comps(supers) if supers is not None else ():
            x = s
            while x is not None and x["t"] != "USER_TYPE":
                x = next(iter(comps(x)), None)
            c.supers.append(identifier(first(x, "REFERENCE_EXPRESSION")) if x is not None else None)
            c.supercall |= s["t"] == "SUPER_TYPE_CALL_ENTRY"
        body = first(n, "CLASS_BODY")
        for m in comps(body) if body is not None else ():
            if m["t"] == "CLASS_INITIALIZER":
                c.inits.append(m)
            elif m["t"] == "SECONDARY_CONSTRUCTOR":
                c.seconds.append(m)
            elif m["t"] == "ENUM_ENTRY":
                c.entries.append((identifier(m), m))
            else:
                for d in self.declare(m, f, c):
                    add(d)
                    if isinstance(d, Cls) and "companion" in d.words:
                        c.companion = d
        return c

    # ---- what a simple name means at the top level
    def lookup(self, f, name):
        """(the declarations that `name` means in file f, outsider): outsider is why it may mean something that is not here."""
        if name in f.imports:
            names = f.imports[name]
            got = self.by_names(names)
            return got, None if got or names[0] == "kotlin" else f"`{name}` is imported from {'.'.join(names[:-1])}, which is not among these files"
        seen = lambda ds: [d for d in ds if "private" not in d.words or d.file is f]
        got = seen(self.top.get((f.pkg, name), []))
        if got:
            return got, None
        found, outsider = [], None
        for p in f.stars:
            if p in self.packages:
                found += seen(self.top.get((p, name), []))
            elif not (p + ".").startswith(HARMLESS):
                outsider = f"`import {p}.*` is of something that is not among these files, so `{name}` may come from there"
        return found, outsider if not found else None

    def by_names(self, names):
        """The declarations that a full name a.b.C.d means: a package, then members."""
        for i in range(len(names) - 1, -1, -1):
            pkg = ".".join(names[:i])
            if pkg not in self.packages:
                continue
            got = self.top.get((pkg, names[i]), [])
            for name in names[i + 1:]:
                got = [m for d in got if isinstance(d, Cls) for m in d.members.get(name, ())]
            if got:
                return got
        return []

    # ---- types
    def type_of(self, ref, f, owner, seen=()):
        """The static type that a TYPE_REFERENCE names, seen from file f inside class owner, or None."""
        if ref is None:
            return None
        n, nullable = ref, False
        while n["t"] in ("TYPE_REFERENCE", "NULLABLE_TYPE", "PARENTHESIZED"):
            nullable |= n["t"] == "NULLABLE_TYPE"
            if first(n, "MODIFIER_LIST") is not None and n["t"] != "TYPE_REFERENCE":
                return None
            inner = [c for c in comps(n) if c["t"] in ("USER_TYPE", "NULLABLE_TYPE", "FUNCTION_TYPE", "PARENTHESIZED", "DYNAMIC_TYPE")]
            if len(inner) != 1:
                return None
            n = inner[0]
        if n["t"] != "USER_TYPE":
            return None
        name = identifier(first(n, "REFERENCE_EXPRESSION"))
        c = owner
        while c is not None:                                  # a type parameter of a class around stands before any type
            plist = first(c.node, "TYPE_PARAMETER_LIST")
            if plist is not None and name in [identifier(x) for x in comps(plist)]:
                return None
            c = c.owner
        args = first(n, "TYPE_ARGUMENT_LIST")
        args = [first(a, "TYPE_REFERENCE") for a in comps(args) if a["t"] == "TYPE_PROJECTION"] if args is not None else []
        qualifier = first(n, "USER_TYPE")
        if qualifier is not None:                             # a.b.C
            names = []
            q = qualifier
            while q is not None:
                names.insert(0, identifier(first(q, "REFERENCE_EXPRESSION")))
                q = first(q, "USER_TYPE")
            got = self.by_names((*names, name))
        else:
            got, c = [], owner
            while c is not None and not got:
                got = [d for d in c.members.get(name, ()) if d.kind in ("class", "typealias")]
                c = c.owner
            if not got:
                got, outsider = self.lookup(f, name)
                got = [d for d in got if d.kind in ("class", "typealias")]
                if not got:
                    if outsider or name in f.imports and f.imports[name][0] != "kotlin":
                        return None
                    if name in ARRAYS or name in PLAIN and not args:
                        return Ty(name, nullable)
                    if name in LISTS and len(args) == 1:
                        item = self.type_of(args[0], f, owner, seen)
                        return Ty(name, nullable, a=item)
                    return None
        if len(got) != 1 or args:
            return None
        d = got[0]
        if d.kind == "typealias":
            if d in seen or first(d.node, "TYPE_PARAMETER_LIST") is not None:
                return None
            t = self.type_of(first(d.node, "TYPE_REFERENCE"), d.file, d.owner, (*seen, d))
            return None if t is None else t.maybe() if nullable else t
        if first(d.node, "TYPE_PARAMETER_LIST") is not None:
            return None
        return Ty("class", nullable, d)

    # ---- constants
    def constant(self, p, seen=()):
        """The number of a `const val`, or None."""
        if p.kind != "prop" or not p.const or p.init is None or p in seen:
            return None
        return self.value(p.init, p.file, p.owner, (*seen, p))

    def value(self, n, f, owner, seen=()):
        t = n["t"]
        if t == "INTEGER_CONSTANT":
            got = int_literal(leaf(kids(n)[0]))
            return got[0] if got else None
        if t == "PARENTHESIZED":
            return self.value(comps(n)[0], f, owner, seen)
        if t == "PREFIX_EXPRESSION" and text(first(n, "OPERATION_REFERENCE")) == "-":
            v = self.value(comps(n)[-1], f, owner, seen)
            return None if v is None else -v
        if t == "BINARY_EXPRESSION" and text(first(n, "OPERATION_REFERENCE")) in "+-*":
            a, b = (self.value(x, f, owner, seen) for x in (comps(n)[0], comps(n)[-1]))
            op = text(first(n, "OPERATION_REFERENCE"))
            return None if a is None or b is None else a + b if op == "+" else a - b if op == "-" else a * b
        if t == "REFERENCE_EXPRESSION":
            got, c = [], owner
            while c is not None and not got:
                got = c.members.get(simple(n), []) or (c.companion.members.get(simple(n), []) if c.companion else [])
                c = c.owner
            got = got or self.lookup(f, simple(n))[0]
            return self.constant(got[0], seen) if len(got) == 1 else None
        return None
