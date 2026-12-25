"""Attribution and call resolution for Java: what javac itself decided, and what the lowering may take from it.

javac is the authority. jvm/AttrDump.java runs javac's attribution (JavacTask.analyze) over all files of a project
at once and writes, on the tree that jvm/TreeDump.java writes, the static type of every expression and the symbol of
every name, call and `new`. Nothing here checks or infers a type; this module only reads those records.

Units. A method or constructor with a body is a unit, named `Owner:name(erased parameter types)`, with Owner the
binary name of its class (java.util.Map$Entry): `java.lang.Math:abs(int)`, `p.C:<init>(int,long)`. The class is the
module of shared/project.py. Two kinds of unit are not methods of the source:

  Owner:<init>(..)   a constructor, as a method on `this` (its first parameter). It allocates nothing. Its tree has
                     what javac puts into every constructor: the super(..) call first, then the instance field
                     initializers in source order, then the body
  Owner:<new>(..)    what `new Owner(..)` does, one per constructor, written by `Project.new_unit`: allocate an object
                     (the one thing the tree cannot say: an Unknown named "allocation: ..", which the evaluator runs as
                     "a new object with no fields yet"; its claim says that it is an object of Owner, not null), store
                     the default of every field of the class and of its superclasses, call Owner:<init>(..) on it,
                     return it

Which calls have one target (`target` below), and so become a `tree.Call` of that unit:

  static method                               the method that javac resolved; the overload is javac's choice
  private instance method                     never overridden
  final instance method, or one whose class is final (javac's FINAL flag: also records, and enums without bodies)
  an inherited method called on a receiver whose static type is a final class: the implementation that javac finds
                                              for that class (MethodSymbol.implementation), if it is not abstract
  super.m(..)                                 not virtual: the method that javac resolved, if it is not abstract
  this(..), super(..) in a constructor        that constructor, on `this`; super() of java.lang.Object does nothing
  new C(..)                                   C:<new>(..), unless C is anonymous, local, or an inner class

Never resolved, each an Unknown with its reason by name:

  a virtual call that a subclass may override, a call of an interface or abstract method
  a call whose receiver is an enclosing instance (Outer.this), or a qualified this / super
  a static method called through an expression, a signature-polymorphic call (MethodHandle.invoke)
  `new` of an anonymous, local or inner class; a constructor call with hidden arguments (an enum's, an inner class's)
  a call that javac did not resolve

A resolved call rests on no guess: the caller depends on the callee's identity and, through shared/project.py, on its
interface, never on its body. What stays assumed is what the whole project assumes: the classes that run are the
sources that were read.
"""
import subprocess
from pathlib import Path

from shared import tree as T
from shared.types import Ty
from .jvm_run import CLASSES, HERE, SCRATCH, TMP, env, jdk, jdk21, records
from .planted import ACTIVE

EXPORTS = [x for p in ("api", "code", "tree", "util")
           for x in ("--add-exports", f"jdk.compiler/com.sun.tools.javac.{p}=ALL-UNNAMED")]
FLAGS = ["-Xmx3g", "-XX:ActiveProcessorCount=2", f"-Djava.io.tmpdir={TMP}", "-Xss64m", *EXPORTS]
BOXED = {"java.lang.Integer": "int", "java.lang.Long": "long", "java.lang.Short": "short", "java.lang.Byte": "byte",
         "java.lang.Character": "char", "java.lang.Boolean": "boolean", "java.lang.Float": "float",
         "java.lang.Double": "double"}
PRIMITIVE = {"byte", "short", "char", "int", "long", "float", "double", "boolean"}
LOCALS = {"local_variable", "parameter", "exception_parameter", "resource_variable", "binding_variable"}
VIRTUAL = "virtual call: a subclass may override the method, so the call has no single target"
INTERFACE = "call of an interface or abstract method: it has no single target"


def compile_attr():
    """AttrDump and TreeDump, compiled together by javac 21 with the exports that AttrDump needs."""
    out = CLASSES / "attr"
    sources = [HERE / "jvm" / "TreeDump.java", HERE / "jvm" / "AttrDump.java"]
    stamp = out / ".stamp"
    if stamp.exists() and stamp.stat().st_mtime >= max(s.stat().st_mtime for s in sources):
        return out
    out.mkdir(parents=True, exist_ok=True)
    Path(TMP).mkdir(parents=True, exist_ok=True)
    home = jdk21()
    subprocess.run(["taskpolicy", "-b", f"{home}/bin/javac", f"-J-Djava.io.tmpdir={TMP}", "-J-XX:ActiveProcessorCount=2",
                    "-encoding", "UTF-8", *EXPORTS, "-d", str(out), *map(str, sources)], check=True, env=env(home))
    stamp.touch()
    return out


def dump_attributed(paths, patch=None, version=21, pos=True):
    """(header, iterator of records) of the files, attributed together in one javac task. patch: "module=folder" when
    the files are the sources of a module of the JDK (java.base)."""
    classes = compile_attr()
    home = jdk(version)
    cmd = ["taskpolicy", "-b", f"{home}/bin/java", *FLAGS, "-cp", str(classes), "AttrDump"]
    if patch:
        cmd += ["-patch", patch]
    if not pos:
        cmd += ["-nopos"]
    return records(cmd, paths, env(home))


def corpus(folder):
    """(files, patch) of a folder of sources. A folder that holds java.base (as JDK's src.zip unpacks) is attributed as
    that module; its module-info.java is left out, since a patched module cannot bring its own."""
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*.java") if p.name != "module-info.java")
    base = folder / "java.base"
    return files, (f"java.base={base}" if base.is_dir() else None)


def norm(t):
    """A type of the dump as the lowering names it: String for java.lang.String, None for no type."""
    if t is None or t == "?":
        return None
    return "String" if t == "java.lang.String" else t


def unit_of(sym):
    return f"{sym['owner']}:{sym['name']}{sym['sig']}"


def new_of(sym):
    return f"{sym['owner']}:<new>{sym['sig']}"


def params_of(sym):
    inner = sym["sig"][1:-1]
    return [norm(p) for p in inner.split(",")] if inner else []


def target(x):
    """What a METHOD_INVOCATION calls: ("unit", unit name, receiver) with receiver one of none, this, expr; or
    ("refuse", reason). The facts are javac's; the decision is the table in the module docstring."""
    sel = x["methodSelect"]
    sym = sel.get("sym") if isinstance(sel, dict) else None
    if not sym or sym.get("k") not in ("method", "ctor"):
        return "refuse", "a call that javac did not resolve"
    mods = sym["mods"]
    if "polymorphic" in mods:
        return "refuse", "a signature-polymorphic call (MethodHandle.invoke): it has no fixed signature"
    if sym["k"] == "ctor":
        return "unit", unit_of(sym), "this"
    q = sel["expression"] if sel["k"] == "MEMBER_SELECT" else None
    if "static" in mods:
        if q is not None and (q.get("sym") or {}).get("k") != "class":
            return "refuse", "a static method called through an expression"
        return "unit", unit_of(sym), "none"
    special = False
    if q is None:
        if sym.get("via") == "outer":
            return "refuse", "a call on an enclosing instance (Outer.this)"
        how = "this"
    elif q["k"] == "IDENTIFIER" and q["name"] == "super":
        special, how = True, "this"
    elif q["k"] == "MEMBER_SELECT" and q["identifier"] in ("super", "this"):
        return "refuse", "a call through a qualified this or super"
    else:
        how = "expr"
    if "abstract" in mods and special:
        return "refuse", INTERFACE
    if special or "private" in mods or "final" in mods or sym["ofinal"]:
        return "unit", unit_of(sym), how
    impl = (x.get("call") or {}).get("impl")
    if impl and not impl["abstract"]:
        return "unit", f"{impl['owner']}:{sym['name']}{impl['sig']}", how
    if "virtual as final" in ACTIVE and "abstract" not in mods:       # the planted fault: the static target, as if final
        return "unit", unit_of(sym), how
    return "refuse", INTERFACE if sym["oiface"] or "abstract" in mods else VIRTUAL


def new_target(x):
    """What a NEW_CLASS makes: ("unit", the <new> unit) or ("refuse", reason)."""
    cls, sym = x.get("cls"), x.get("sym")
    if x.get("classBody") is not None:
        return "refuse", "new of an anonymous class"
    if not cls or not sym or sym.get("k") != "ctor":
        return "refuse", "a new that javac did not resolve"
    if x.get("enclosingExpression") is not None or cls["inner"]:
        return "refuse", "new of an inner class (it holds an enclosing instance)"
    if cls["local"]:
        return "refuse", "new of a local class (it may capture variables)"
    return "unit", new_of(sym)


class Project:
    """The units of a set of attributed files, for the lowering, the evaluator and shared/project.py (as its adapter:
    `tree(fn)` and `module(fn)`)."""

    def __init__(self, recs):
        from . import jlower
        self.methods, self.classes, self.trees, self.reports = {}, {}, {}, {}
        self.header = None
        for r in recs:
            if r.get("tree") is None:
                continue
            for c, path in jlower.classes_of(r["tree"]):
                sym = c.get("sym")
                if not sym:
                    continue
                self.classes[sym["name"]] = (c, path)
                for m in c.get("members", []):
                    if m["k"] == "METHOD" and m.get("body") is not None and m.get("sym"):
                        self.methods[unit_of(m["sym"])] = (m, c, path)

    def overloads(self, fn):
        """The other units of the same class and name with as many parameters (for the planted fault)."""
        head, n = fn.partition("(")[0], fn.count(",") if not fn.endswith("()") else -1
        return sorted(u for u in self.methods if u != fn and u.partition("(")[0] == head
                      and (u.count(",") if not u.endswith("()") else -1) == n)

    def module(self, fn):
        return fn.partition(":")[0]

    def tree(self, fn):
        if fn not in self.trees:
            self.trees[fn] = self.make(fn)
        return self.trees[fn]

    def make(self, fn):
        from . import jlower
        from .proposed import number_sites
        owner, _, rest = fn.partition(":")
        if rest.startswith("<new>"):
            return self.new_unit(owner, rest)
        got = self.methods.get(fn)
        if got is None:
            return None
        m, c, path = got
        low = jlower.Attributed(c, ".".join(path), self)
        f = number_sites(low.method(m))
        self.reports[fn] = low.report
        return f

    def fields(self, owner):
        """(class, name, type) of every instance field of a class and of its superclasses, or None if one of the
        classes was not read."""
        out = []
        while owner and owner != "java.lang.Object":
            got = self.classes.get(owner)
            if got is None:
                return None
            c = got[0]
            for m in c.get("members", []):
                s = m.get("sym") if m["k"] == "VARIABLE" else None
                if s and not s.get("static"):
                    out.append((owner, m["name"], norm(m.get("ty"))))
            owner = c["sym"]["super"]
        return out

    def new_unit(self, owner, rest):
        """Owner:<new>(sig): see the module docstring."""
        from .proposed import number_sites
        init = f"{owner}:<init>{rest[5:]}"
        got = self.methods.get(init)
        if got is None:
            return None
        m = got[0]
        this = lambda: T.Name("this", "local")
        params = [(p["name"], jlower_kind(norm(p.get("ty"))), "plain") for p in m["parameters"]]
        body = [T.Assign((this(),), T.Unknown((), f"allocation: a new object of {owner}", f"a new {owner.rpartition('.')[2]}",
                                              claim=(Ty("other", cls=owner), ())))]
        fields = self.fields(owner)
        if fields is None:
            body.append(T.Do(T.Unknown((), "the fields of a superclass that was not read")))
        else:
            for cls, name, t in fields:
                if "no field defaults" in ACTIVE:
                    continue
                zero = False if t == "boolean" else 0 if t in PRIMITIVE else None
                if t in ("float", "double"):
                    zero = T.Unknown((), "a floating-point literal: IEEE 754 is not modelled")
                else:
                    zero = T.Const(zero)
                body.append(T.Assign((T.Attr(this(), f"{cls}.{name}"),), zero))
        body.append(T.Do(T.Call(init, (this(), *(T.Name(p[0], "local") for p in params)), f"call of {init}", "nothing")))
        body.append(T.Return(this()))
        return number_sites(T.Function(f"{owner}.<new>", tuple(params), tuple(body), False, frozenset(), {}))


def jlower_kind(t):
    from .jlower import kind_of
    return kind_of(t)


def project_of(paths, patch=None):
    header, recs = dump_attributed(paths, patch)
    recs = list(recs)
    p = Project(recs)
    p.header = header
    return p, recs
