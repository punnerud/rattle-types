"""The meaning of the checking tree: which obligations it has, and what is known at each of them.

`check(function, language)` runs the tree on unknown values. Every path keeps its hypotheses: facts about numbers that
never change (a variable that is assigned gets a new number). What can change is in the state: which value a name has,
how long a list is, what an attribute holds, which keys a map has. `State.forget` is the only place where that is lost.

Nothing is decided here. The result is a list of goals with hypotheses; prove.py gives them to AnTT. What IS trusted
here: that the goals are all there, and that their hypotheses hold on the path. DESIGN.md section 9.

A hypothesis may rest on an assumption about a type. It is a Tag, it stays with the hypothesis and with the numbers
made under it, and whatever is proved from it carries it.
"""
from dataclasses import dataclass, field
from . import tree as T
from . import formulas, refine, templates
from .assume import GUESSED
from .linear import Lin, Meter, Work, atom, follows, lin, make

CAP, STEPS, WORK, ROUNDS, DEPTH = 8, 30_000, 12_000, 6, 3    # paths kept apart, nodes run, work for the helper,
                                                             # turns of a loop's analysis, nested loops
SCALAR = {"int", "bool", "float", "none", "text", "bytes"}
SIZED = {"text", "bytes", "tuple", "list", "range"}
KEEP = [CAP]                                                   # paths kept apart from one statement to the next: anyport/ asks for more
FACE_STEPS, TREE = 30_000, 90_000                            # nodes run for one interface, and for the interfaces below one
ALWAYS = ("always",)
ENTRY = ("entry",)                                           # a pseudo-key of a parameter's map: no key that it had at entry is gone.
                                                             # It is lost wherever a key may be lost (the border, project.py)
OFF = set()                                                  # levers switched off, for measuring: templates, mapkeys, narrow


@dataclass(frozen=True)
class Tag:
    """An assumption. cls: declared, guess, method, test (types); fixed, operators, alias, name (effects)."""
    cls: str
    text: str
    of: int = 0                # the value that it is about
    kinds: tuple = ()          # and the kinds that it allows

    def __repr__(self):
        return self.text


OPERATORS = Tag("operators", "operators, attribute reads, tests and iteration on values of unknown type change nothing that is used here")
NUMBER, SIZE = ("int", "bool"), ("text", "bytes", "tuple", "list", "range")


class TooLarge(Exception):
    pass


class V:
    """What is known of a value. num: its number, if it is one. obj: which object it is, where that matters."""
    __slots__ = ("kind", "tags", "num", "obj", "items", "const", "name", "data", "ty")

    def __init__(self, kind, tags=frozenset(), num=None, obj=None, items=None, const=None, name="a value", data=None, ty=None):
        self.kind, self.tags, self.num, self.obj = kind, frozenset(tags), num, obj
        self.items, self.const, self.name, self.data = items, const, name, data
        self.ty = ty               # (types.Ty, tags) if a declaration says what it is: its items, members, or "or none"

    def but(self, **kw):
        return V(**{**{k: getattr(self, k) for k in V.__slots__}, **kw})

    def key(self):
        """Equal keys: the same key of a map. None: not known."""
        if self.const is not None:
            return "const", self.kind, repr(self.const)
        return ("num", self.num) if self.kind == "int" and self.num is not None else ("obj", self.obj) if self.obj else None


class State:
    __slots__ = ("run", "env", "lens", "kind", "keys", "attrs", "hyps", "escaped", "typed")

    def __init__(self, run):
        self.run, self.env, self.lens, self.kind, self.keys, self.attrs = run, {}, {}, {}, {}, {}
        self.hyps, self.escaped, self.typed = (), frozenset(), {}

    def copy(self):
        s = State(self.run)
        s.env, s.lens, s.kind, s.keys, s.attrs = dict(self.env), dict(self.lens), dict(self.kind), dict(self.keys), dict(self.attrs)
        s.hyps, s.escaped, s.typed = self.hyps, self.escaped, dict(self.typed)
        return s

    def add(self, kind, t, tags=(), origin=None):
        if t.parts or not {"le": t.const <= 0, "eq": t.const == 0, "ne": t.const != 0}[kind]:
            self.hyps += (((kind, t), frozenset(tags), origin),)

    # ---- numbers
    def fresh(self, sort, tags=(), src="", base=None):
        self.run.count += 1
        a = (sort, self.run.count)
        self.run.info[a] = (frozenset(tags), src, base)
        return atom(*a)

    def linked(self, t, tags, src=None):
        """A number that equals t if the tags hold."""
        tags = frozenset(tags)
        if tags <= self.run.tags(t):
            return t
        sort = "n" if len(t.parts) == 1 and not t.const and t.parts[0][0][0] == "n" and t.parts[0][1] == 1 else "z"
        new = self.fresh(sort, self.run.tags(t) | tags, src or self.run.src(t), t)
        self.add("eq", new - t, tags, "link")
        return new

    def number(self, v):
        """v as a number, or None. For a value of unknown type its number rests on the guess that it is one."""
        if v.kind == "bool" and v.num is None:
            if isinstance(v.const, bool):
                return Lin(int(v.const))
            v.num = self.fresh("n", v.tags, v.name)
            self.add("le", v.num - 1, v.tags)
        return v.num if v.kind in ("int", "bool", "any") else None

    def length(self, v):
        """How long v is now, or None."""
        if v.kind == "tuple" and v.items is not None:
            return Lin(len(v.items))
        if v.kind in ("text", "bytes") and v.const is not None:
            return Lin(len(v.const))
        if v.kind not in SIZED and v.kind not in ("any", "map", "set"):
            return None
        if v.obj not in self.lens:
            guess = {Tag("guess", f"{v.name}: a text, bytes, tuple or list", v.obj, SIZE)} if v.kind == "any" else ()
            self.lens[v.obj] = self.fresh("n", v.tags | set(guess), f"the length of {v.name}")
            self.kind[v.obj] = v.kind
        t = self.lens[v.obj]
        return t if v.tags <= self.run.tags(t) else self.linked(t, v.tags)

    # ---- values
    def any(self, name="a value", src=None, tags=()):
        self.run.count += 1
        obj = self.run.count
        guess = Tag("guess", f"{name}: an int", obj, NUMBER)
        self.escaped |= {obj}
        return V("any", tags, self.fresh("z", {guess, *tags}, src or name), obj, name=name)

    def new(self, kind, length=None, tags=(), name="a new value", items=None, const=None):
        """A value of this kind that nothing else can reach yet."""
        if kind == "any":
            return self.any(name, tags=tags)
        if kind == "int":
            return V("int", tags, self.fresh("z", tags, name), name=name)
        if kind in ("none", "float", "bool", "other"):
            return V(kind, tags, name=name)
        if kind == "ref":
            return self.ref(name, tags)
        self.run.count += 1
        v = V(kind, tags, obj=self.run.count, items=items, const=const, name=name)
        self.kind[v.obj] = kind
        if items is None and const is None:
            self.lens[v.obj] = self.fresh("n", tags, f"the length of {name}") if length is None else length
        return v

    def ref(self, name="a reference", tags=(), fresh=False):
        """A reference (kind ref): obj is the record that it points to, num its address, which is 0 for nil and for
        nothing else. fresh: to a record made here, which is not nil and which nothing else refers to. Otherwise nothing
        is known of it: it may be nil, and it may be any record that others hold."""
        self.run.count += 1
        obj = self.run.count
        self.kind[obj] = "record"
        t = self.fresh("n", tags, f"the address of {name}")
        if fresh:
            self.add("le", -t + 1, tags)
        else:
            self.escaped |= {obj}
        return V("ref", tags, t, obj, name=name)

    def written(self, cls=None, obj=None):
        """A place of alias class cls was written through the record obj: what is known of any other place that it
        may be is lost. cls None: an item of a list was written, which may be a place of any class in a record that
        others hold. Kept: places of another class; other fields of the same record; and, since a record that was
        made here and never given away is no other record, every field of such a record, and every field of others
        when the store went into one."""
        for key in [k for k in self.attrs if isinstance(k[1], tuple) and k[1][0] == "field"]:
            other, (_, _, c) = key
            if other == obj or cls is not None and c != cls and "?" not in (cls, c):
                continue
            if other not in self.escaped or obj is not None and obj not in self.escaped:
                continue
            del self.attrs[key]

    def escape(self, v):
        """Code that is not seen here may hold v from now on."""
        if v.obj:
            self.escaped |= {v.obj}
        for x in v.items or ():
            self.escape(x)

    # ---- what can be lost
    def forget(self, under=None, everything=False, spare=None):
        """The ONE place where knowledge is lost, because code that is not seen may have run.

        under: None for unknown code. A set of tags where the code is known to change nothing IF the tags hold; then
        what is known stays, and carries them.
        everything: values that no unseen code can reach, too (the analysis of loops and handlers uses this).
        spare: an object whose length the caller has set already.

        Lost are the names that a nested function can rebind, the lengths of all objects that can change and that have
        escaped, the keys of such maps, and all attributes and module-level names. Kept are numbers, texts, bytes and
        tuples, a local name's value, and an object that was made here and never given away."""
        for name in sorted(self.run.shared & self.env.keys()):        # in one order: atoms are numbered as they come
            v = self.env[name]
            self.env[name] = self.any(name, f"{name}, which a nested function rebinds") if under is None else self.under(v, under)
        for obj, t in list(self.lens.items()):
            kind = self.kind[obj]
            if kind in T.FIXED or obj == spare or not (everything or obj in self.escaped):
                continue
            why = f"{self.run.src(t).removesuffix(', which an unknown call may change')}, which an unknown call may change"
            if under is not None:
                self.lens[obj] = self.linked(t, under, self.run.src(t))
            elif kind == "any":                     # a text, bytes or tuple would not change: an assumption
                name = self.run.src(t).removeprefix("the length of ")
                self.lens[obj] = self.linked(t, {Tag("fixed", f"{name}: a text, bytes or tuple, which no call can change", obj, ("text", "bytes", "tuple", "range"))}, why)
            else:
                self.lens[obj] = self.fresh("n", self.run.tags(t), why)
        for (obj, key), tags in list(self.keys.items()):
            if everything or obj in self.escaped and obj != spare:
                if key == ALWAYS and not everything:
                    continue
                if under is not None and (obj, ALWAYS) in self.keys and key in self.run.always.get(obj, ()):
                    continue                       # the declaration keeps this key, whatever the code does
                if under is None:
                    del self.keys[obj, key]
                else:
                    self.keys[obj, key] = tags | under
        for (obj, key), tags in list(self.keys.items()):
            if key == ALWAYS:                      # a map whose declaration names keys that are always there
                for k in self.run.always[obj]:
                    self.keys.setdefault((obj, k), tags)
        for k, v in list(self.attrs.items()):
            if under is None:
                if not everything and isinstance(k[1], tuple) and k[1][0] == "field" and k[0] not in self.escaped:
                    continue                       # a field of a record that was made here and never given away
                del self.attrs[k]
            else:
                self.attrs[k] = self.under(v, under)

    def under(self, v, tags):
        """The same value, if the tags hold."""
        if tags <= v.tags:
            return v
        return v.but(tags=v.tags | tags, num=self.linked(v.num, tags) if v.num is not None else None,
                     items=tuple(self.under(x, tags) for x in v.items) if v.items is not None else None)

    def changed(self, v, length):
        """v has a new length. So has every other name of the same object, and any may be one."""
        if v.obj in self.escaped:
            same = frozenset({Tag("alias", f"{v.name} is no other name of a list that is used here", v.obj)})
            old = self.lens.get(v.obj)
            for obj in list(self.lens):
                if obj != v.obj and obj in self.escaped and self.kind[obj] not in T.FIXED:
                    self.lens[obj] = self.linked(self.lens[obj], same)
            for k in [k for k in self.keys if k[0] != v.obj and k[0] in self.escaped]:
                self.keys[k] = self.keys[k] | same
        self.lens[v.obj] = length
        self.kind[v.obj] = v.kind


@dataclass
class Goal:
    """One way to reach an obligation. formulas: all must hold. tags: what it rests on apart from its hypotheses."""
    formulas: tuple
    hyps: tuple
    tags: frozenset
    typed: dict
    needs: tuple = ()          # requirements on the callers under which the hypotheses hold at all (boundary.Req): a key
                               # that a parameter's map must have at entry. Such a goal is moved, never proved
    hop: int = 0               # how many callers a requirement has been moved through before it became this goal


@dataclass
class Site:
    kind: str                  # one of tree.OBLIGATIONS
    at: tuple
    goals: list = field(default_factory=list)
    stuck: list = field(default_factory=list)    # reasons why no goal can be stated on some path
    void: list = field(default_factory=list)     # tags under which a path has no obligation here, such as formatting
    about: tuple = ()          # of a site at a call or a return (the border, project.py): what is asked there, and for which unit


class Out:
    def __init__(self, go=(), brk=(), cont=()):
        self.go, self.brk, self.cont = list(go), list(brk), list(cont)


def show(e):
    match e:
        case T.Name(id=n):
            return n
        case T.Attr(e=x, name=n) | T.Field(e=x, name=n):
            return f"{show(x)}.{n}"
        case T.Ref(e=x) | T.NonNil(e=x):
            return show(x)
        case T.Record(type=n):
            return f"a new {n}"
        case T.Item(seq=x):
            return f"an item of {show(x)}"
        case T.Cut(seq=x):
            return f"a slice of {show(x)}"
        case T.Reslice(seq=x):
            return f"a part of {show(x)}"
        case T.Method(e=x, name=n):
            return f"the result of {show(x)}.{n}()"
        case T.Apply(shown=s) | T.Unknown(shown=s) | T.Call(shown=s):
            return s
    return "a value"


def bound(nodes):
    """The names that these nodes may bind in the function's own scope."""
    out = set()

    def target(t):
        if isinstance(t, T.Name):
            out.add(t.id)
        elif isinstance(t, T.Make):
            for x in t.items:
                target(x)
        elif isinstance(t, T.Star):
            target(t.e)

    def go(x):
        if isinstance(x, (tuple, list)):
            for y in x:
                go(y)
        if not isinstance(x, T.Loose) or isinstance(x, T.Later):
            return
        if isinstance(x, (T.Assign, T.Delete, T.With)):
            for t in x.targets:
                target(t)
        elif isinstance(x, (T.Aug, T.For)):
            target(x.target)
        elif isinstance(x, T.Walrus):
            out.add(x.name)
        elif isinstance(x, T.UnknownStmt):
            out.update(x.stores)
        elif isinstance(x, T.Comp):
            for t, _, _ in x.gens:
                target(t)
        elif isinstance(x, T.Try):
            out.update(h[1] for h in x.handlers if h[1])
        elif isinstance(x, T.Cases):
            for names, _, _ in x.arms:
                out.update(names)
        for f in x.__dataclass_fields__:
            if f != "at":
                go(getattr(x, f))
    go(nodes)
    return out


class Run:
    def __init__(self, f, language, simple=False, context=None, extra=None, limit=STEPS):
        language.check()
        self.f, self.lang, self.simple, self.context = f, language, simple, context
        self.extra, self.limit, self.claims = extra or {}, limit, getattr(f, "claims", None)
        self.always = {}                           # a declared map -> the keys that its declaration says it always has
        self.origins, self.said = {}, {}           # of each loop fact: where the candidate came from; its text, if it has one
        self.returns = []                          # what each return gives a caller: project.summary
        self.count, self.info, self.sites, self.invs = 0, {}, {}, {}
        self.mute, self.steps, self.depth, self.shared, self.entry = 0, 0, 0, f.shared, set()
        self.cache, self.loops, self.dyn = {}, 0, set()
        self.entry_of, self.entry_obj, self.entry_key = {}, {}, {}      # the border, project.py
        self.refined = any(isinstance(x, (refine.Meets, refine.Known)) for x in T.walk(f.body))       # does it have values of a type with a condition?
        self.cap = 4 * CAP if self.refined else CAP                    # inside one expression: every fixed-width operator makes three paths
        self.seen_by = set()                        # the local names that a nested function made so far reads: it sees whatever
                                                   # the name is bound to when it runs, also a value that is stored later

    def tags(self, t):
        out = set()
        for a in t.atoms():
            if a[0] in ("n", "z"):
                out |= self.info[a][0]
        return frozenset(out)

    def src(self, t):
        return next((self.info[a][1] for a, _ in t.parts if a in self.info), "a number")

    # ---- the function
    def run(self):
        s = State(self)
        me = self.f.me
        for name, kind, how in self.f.params:
            claim = self.claims.params.get(name) if self.claims is not None else None
            if me and name == me["param"] and how == "plain":       # the receiver: an object of a known class
                self.count += 1
                v = V("other", {Tag(*me["tag"])}, obj=self.count, name=name, data=("self",))
                if claim and claim[0].cls:
                    v.ty = (claim[0], frozenset())
                s.escape(v)
            elif how == "plain" and claim and claim[0].known():
                v = self.declared(s, claim[0], boundary.claim_tags(self, claim[1], ("param", name)), name)
            elif how == "plain":
                tags = {Tag("declared", f"{name}: {kind}, as declared")} if kind else ()
                v = s.new(kind, tags=tags, name=name) if kind else s.any(name)
                s.escape(v)
            else:                                  # made for this call, so nobody else has it
                v = s.new("tuple" if how == "star" else "map", name=name)
            s.env[name] = v
            for t in (v.num, s.length(v) if v.kind != "none" else None):
                if t is not None and not self.f.generator and name not in self.shared:
                    self.entry |= t.atoms()
            boundary.entered(self, s, name, v, how)
        for fact in getattr(self.f, "given", ()):
            self.given(s, *fact)
        out = self.block([s], self.f.body)
        if out.go:                                 # it may reach its end, and returns None
            self.returned(out.go[0], V("none", name="none"), None)
        return self

    def given(self, s, op, l, r, assume):
        """A fact at entry that a declaration claims (Function.given). It is a hypothesis under its assumption."""
        got = self.many(s, (l, r))
        nums = [got[0][0].number(v) if v.kind in ("int", "bool") else None for v in got[0][1]] if len(got) == 1 else [None]
        if len(got) != 1 or got[0][0] is not s or None in nums or op not in ("le", "lt", "ge", "gt", "eq", "ne"):
            raise T.Unsupported("a given fact that is no comparison of two numbers known at entry")
        tags = frozenset({Tag(*assume)}).union(*(v.tags for v in got[0][1]))
        t = nums[0] - nums[1]
        kind, t = {"le": ("le", t), "lt": ("le", t + 1), "ge": ("le", -t), "gt": ("le", -t + 1), "eq": ("eq", t), "ne": ("ne", t)}[op]
        s.add(kind, t, tags, "given")

    def declared(self, s, ty, tags, name, fresh=False):
        """A value as a declaration says it is (types.Ty). Whatever follows from it carries the declaration's tags.
        Others may hold the object, unless it is fresh."""
        tags = frozenset(tags)
        if not ty.known():
            return s.any(name)
        if ty.opt:                                 # it may be none: nothing follows until a test says which
            v = s.any(name)
            v.ty = (ty, tags)
            return v
        if ty.kind == "tuple" and ty.items is not None:
            v = s.new("tuple", items=tuple(self.declared(s, t, tags, f"an item of {name}") for t in ty.items), tags=tags, name=name)
        elif ty.kind == "other":
            self.count += 1
            v = V("other", tags, obj=self.count, name=name)
        else:
            v = s.new(ty.kind, tags=tags, name=name)
            for key in ty.keys or () if ty.kind == "map" else ():
                s.keys[v.obj, tuple(key)] = tags
            if ty.kind == "map" and ty.keys:           # the declaration says that these keys are always there: unknown code
                s.keys[v.obj, ALWAYS] = tags          # keeps them (State.forget), until this function removes a key itself
                self.always[v.obj] = tuple(map(tuple, ty.keys))
        if v.obj and not fresh:
            s.escape(v)
        v.ty = (ty, tags)
        return v

    def claimed(self, o, name):
        """What a declaration says of an attribute or method of o: (how, Ty, tags), or None. how: attr (a plain
        attribute: reading it runs no code), property, method (the type is the result's)."""
        if o.ty is None or o.ty[0].cls is None or o.kind != "other" or self.claims is None:
            return None
        got = self.claims.member(o.ty[0].cls, name)
        if got is None:
            return None
        return got[0], got[1], o.ty[1] | o.tags | {Tag(c, t) for c, t in got[2]}

    def returned(self, s, v, node=None):
        if not self.mute and not self.later_depth:
            from .project import summary
            self.returns.append(summary(self, s, v))
            boundary.returning(self, s, node, v)

    def site(self, kind, node):
        if self.mute:
            return Site(kind, node.at)
        return self.sites.setdefault((kind, node.at), Site(kind, node.at))

    def goal(self, s, kind, node, formulas, tags):
        site = self.site(kind, node)
        site.goals.append(Goal(tuple(formulas), s.hyps, frozenset(tags), s.typed))
        for f, t in formulas:                      # past this point the operation has not failed
            s.add(f, t, tags, "after")

    # ---- statements
    def block(self, states, body):
        out = Out(states)
        for x in body:
            if not out.go:
                break
            go, out.go = self.few(out.go), []
            for s in go:
                o = self.stmt(s, x)
                out.go += o.go
                out.brk += o.brk
                out.cont += o.cont
        out.go = self.few(out.go)
        return out

    def few(self, states):
        """States that differ only in their hypotheses become one; too many become one by forgetting the difference."""
        groups = {}
        for s in states:
            key = (tuple(sorted((k, id(v)) for k, v in s.env.items())), tuple(sorted(s.lens.items(), key=repr)),
                   frozenset(kv for kv in s.keys.items() if kv[0][1] != ENTRY), tuple(sorted(((k, id(v)) for k, v in s.attrs.items()), key=repr)))
            groups.setdefault(key, []).append(s)
        out = [self.meet(g) if len(g) > 1 else g[0] for g in groups.values()]
        return out if len(out) <= KEEP[0] else [self.meet(out)]

    def meet(self, states):
        first, s = states[0], states[0].copy()
        common = set(first.hyps).intersection(*(set(x.hyps) for x in states[1:]))
        s.hyps = tuple(h for h in first.hyps if h in common)
        s.escaped = frozenset().union(*(x.escaped for x in states))
        s.typed = {a: t for a, t in first.typed.items() if all(x.typed.get(a) == t for x in states)}
        for name in sorted(set().union(*(x.env for x in states))):
            vs = [x.env.get(name) for x in states]
            if any(v is None for v in vs):
                s.env[name] = s.any(name, f"{name}, which some path does not set")
            elif any(v is not vs[0] for v in vs):
                s.env[name] = self.join(s, name, vs)
        s.lens, kinds = {}, {}
        for x in states:
            kinds.update(x.kind)
        for obj in set().union(*(x.lens for x in states)):
            ts = [x.lens.get(obj) for x in states]
            if None not in ts:
                s.lens[obj] = ts[0] if all(t == ts[0] for t in ts) else \
                    s.fresh("n", frozenset().union(*map(self.tags, ts)), f"{self.src(ts[0])}, which differs between paths")
        s.kind = kinds
        for v in s.env.values():                   # a joined value is new, and was given no length above
            if v.obj and v.obj not in s.kind:
                s.kind[v.obj] = v.kind
        s.keys = {k: t.union(*(x.keys[k] for x in states)) for k, t in first.keys.items() if all(k in x.keys for x in states)}
        s.attrs = {k: v for k, v in first.attrs.items() if all(x.attrs.get(k) is v for x in states)}
        return s

    def join(self, s, name, vs, why="which differs between paths"):
        kinds, tags = {v.kind for v in vs}, frozenset().union(*(v.tags for v in vs))
        src = f"{name}, {why}"
        if "ref" in kinds:                         # one name for what were several records: from here on none of them is
            for v in vs:                           # known to be another record than the rest
                s.escape(v)
            if kinds <= {"ref", "none"}:
                return s.ref(name, tags)
        if kinds <= {"int", "bool"}:
            return V("int", tags, s.fresh("z", tags.union(*(self.tags(v.num) for v in vs if v.num is not None)), src), name=name)
        ty = vs[0].ty if all(x.ty == vs[0].ty for x in vs) else None
        if len(kinds) == 1 and (k := next(iter(kinds))) not in ("any", "range"):
            if ty is not None and not ty[0].opt and ty[0].kind == k:
                return self.declared(s, ty[0], tags | ty[1], name)
            v = s.new(k, tags=tags, name=name)
            if v.obj:
                s.escape(v)
            return v
        v = s.any(name, src)
        if ty is not None and ty[0].opt:
            v.ty = ty
        nums = [x.num for x in vs]
        if kinds <= {"any", "int"} and None not in nums:
            v.num = s.fresh("z", tags.union(*(self.tags(n) for n in nums)), src)
        return v

    def stmt(self, s, x):
        self.step()
        match x:
            case T.Assign(targets=ts, e=e):
                out = self.ev(s, e)
                for t in ts:
                    out = [(b, v) for a, v in out for b in self.store(a, t, v)]
                return Out([a for a, _ in out])
            case T.Aug(target=t, op=op, e=e):
                return Out(self.aug(s, x, t, op, e))
            case T.Do(e=e):
                return Out([a for a, _ in self.ev(s, e)])
            case T.If(c=c, then=a, orelse=b):
                yes, no = [], []
                for q, ok in self.cond(s, c):
                    (yes if ok else no).append(q)
                o, p = self.block(self.few(yes), a), self.block(self.few(no), b)
                return Out(o.go + p.go, o.brk + p.brk, o.cont + p.cont)
            case T.While():
                return self.loop(s, x, bound(x))
            case T.For(seq=e):
                out = Out()
                for a, v in self.ev(s, e):
                    out.go += self.loop(a, x, bound(x), v).go
                return out
            case T.Return(e=e):
                for a, v in self.ev(s, e):
                    self.returned(a, v, x)
                return Out()
            case T.Raise(reads=es):
                self.many(s, es)
                return Out()
            case T.Break():
                return Out((), [s])
            case T.Continue():
                return Out((), (), [s])
            case T.Delete(targets=ts):
                states = [s]
                for t in ts:
                    states = [b for a in states for b in self.delete(a, t)]
                return Out(states)
            case T.Try():
                return self.try_(s, x)
            case T.With(reads=es, targets=ts, body=b):
                states = [a for a, _ in self.many(s, es)]
                for a in states:
                    a.forget()
                    for n in bound([T.With((), ts, ())]):
                        a.env[n] = a.any(n)
                    for t in ts:
                        if not isinstance(t, T.Name):
                            self.store(a, t, a.any("a value"))
                swallowed = [self.havoc(a.copy(), b) for a in states]
                out = self.block(states, b)
                for a in out.go + out.brk + out.cont:
                    a.forget()
                out.go += swallowed
                return out
            case T.Cases(e=e, arms=arms):
                out = Out()
                for a, v in self.ev(s, e):
                    self.operator(a, v)
                    for names, guard, body in arms:
                        b = a.copy()
                        for n in names:
                            b.env[n] = b.any(n)
                        states = [c for c, ok in self.cond(b, guard) if ok] if guard else [b]
                        o = self.block(states, body)
                        out = Out(out.go + o.go, out.brk + o.brk, out.cont + o.cont)
                return out
            case T.UnknownStmt(reads=es, stores=names):
                out = []
                for a, vs in self.many(s, es):
                    for v in vs:
                        a.escape(v)
                    a.forget()
                    for n in names:
                        a.env[n] = a.any(n)
                    out.append(a)
                return Out(out)
        raise TypeError(f"{type(x).__name__} is no statement of the checking tree")

    def step(self):
        self.steps += 1
        if self.steps > self.limit:
            raise TooLarge

    def havoc(self, s, nodes):
        """Some of these nodes have run, nobody knows how far."""
        s.forget(everything=True)
        for n in bound(nodes):
            s.env[n] = s.any(n, f"{n}, after an error may have cut its block short")
        for v in list(s.env.values()):
            s.escape(v)
        return s

    def try_(self, s, x):
        hurt = self.havoc(s.copy(), x.body)
        out = self.block([s], x.body)
        if x.orelse:
            o = self.block(out.go, x.orelse)
            out = Out(o.go, out.brk + o.brk, out.cont + o.cont)
        for reads, name, body in x.handlers:
            for a, _ in self.many(hurt.copy(), reads):
                if name:
                    a.env[name] = a.any(name)
                o = self.block([a], body)
                out = Out(out.go + o.go, out.brk + o.brk, out.cont + o.cont)
        if x.final:                                # also on the way out of the function, or of the loop
            self.block([self.havoc(s.copy(), [x.body, x.handlers, x.orelse])], x.final)
            a, b, c = (self.block(q, x.final) for q in (out.go, out.brk, out.cont))
            out = Out(a.go, a.brk + b.go + b.brk + c.brk, a.cont + b.cont + c.go + c.cont)
        return out

    # ---- loops
    def loop(self, s, x, names, seq=None):
        """A loop from one state. First what a turn can change, by running the body until nothing new turns up; then
        which simple facts hold at every turn; then the body once more for its obligations and for those facts."""
        self.depth += 1
        self.loops += 1
        k = f"#{self.loops}"
        if seq is not None:
            s.env[k] = V("int", num=Lin(0), name="a counter")
            names = names | {k}
            if seq.kind in ("any", "other"):
                self.operator(s, seq)
        plan = {"names": {n: None for n in sorted(names)}, "lens": {}, "link": {}, "gone": set(), "attrs": set(), "escaped": s.escaped}
        self.mute += 1
        try:
            for turn in range(ROUNDS):
                h, m = self.head(s, plan)
                backs, _ = self.turn(h.copy(), x, seq, k)
                if not self.differ(s, h, m, backs, plan):
                    break
            else:
                plan["all"] = True
            for obj, tags in plan["link"].items():         # the same names for the same lengths before the loop
                if obj in s.lens:
                    s.lens[obj] = s.linked(s.lens[obj], tags)
            cands = [] if self.simple or self.depth > DEPTH else self.invariants(s, x, seq, k, plan)
        finally:
            self.mute -= 1
        h, m = self.head(s, plan)
        lid = None
        if cands:
            lid = self.loops = self.loops + 1
            cands = [((f[0], f[1].put({a: atom(*b) for a, (b, _) in zip(plan["heads"], m)})), origin) for f, origin in cands]
            h.hyps += tuple((f, frozenset(), ("inv", lid, i)) for i, (f, _) in enumerate(cands))
        backs, exits = self.turn(h.copy(), x, seq, k)
        if lid is not None and not self.mute:
            for i, (f, origin) in enumerate(cands):
                self.invs["inv", lid, i] = self.inv_goals(f, m, s, backs, origin)
                self.origins["inv", lid, i] = origin
                self.said["inv", lid, i] = (x.at[0], self.say(f, h))
        for q in exits:
            q.env.pop(k, None)
        self.depth -= 1
        return Out(self.few(exits))

    def head(self, s, plan):
        """The state at the top of any turn, and the numbers in it that a turn can change: (atom, how to read it)."""
        h, m = s.copy(), []
        if plan.get("all"):
            h.forget(everything=True)
            h.keys, h.attrs = {}, {}
            h.escaped |= {obj for obj, kind in h.kind.items() if kind == "record"}
        h.escaped |= plan["escaped"]
        for n, how in plan["names"].items():
            old = s.env.get(n)
            if n.startswith("#"):
                h.env[n] = V("int", num=h.fresh("n", (), "a loop's counter"), name="a counter")
            elif how is None and old is not None and not plan.get("all"):
                vs = [old]
                h.env[n] = self.join(h, n, vs, "which a loop changes")
            elif how is None or plan.get("all"):
                h.env[n] = h.any(n, f"{n}, which a loop changes")
            else:
                h.env[n] = self.join(h, n, ([old] if old is not None else []) + how, "which a loop changes")
                if old is None or h.env[n].kind == "any":      # one claim about the name itself, not about each turn's values
                    h.env[n] = h.any(n, f"{n}, which a loop {'sets' if old is None else 'changes'}")
            if h.env[n].num is not None:
                m.append((h.env[n].num.parts[0][0], ("name", n)))
        for obj, tags in plan["link"].items():
            if obj in h.lens:
                h.lens[obj] = h.linked(h.lens[obj], tags)
        for obj in plan["lens"]:
            if obj in h.lens:
                h.lens[obj] = h.fresh("n", plan["lens"][obj] | self.tags(h.lens[obj]), f"{self.src(h.lens[obj])}, which a loop changes")
                m.append((h.lens[obj].parts[0][0], ("len", obj)))
        for key in plan["gone"]:
            h.keys.pop(key, None)
        for key in plan["attrs"]:
            h.attrs.pop(key, None)
        return h, m

    def differ(self, s, h, m, backs, plan):
        """Add to the plan what the turns changed that the head does not allow for. True if there was anything."""
        new = False
        for b in backs:
            if not (b.escaped & (h.escaped | set(h.kind))) <= h.escaped:
                plan["escaped"] |= b.escaped & set(h.kind)
                new = True
            for n in plan["names"]:
                v, top = b.env.get(n), h.env.get(n)
                if n.startswith("#") or v is None or v is top:
                    continue
                if v.kind == "ref" and v.obj in h.kind and v.obj not in h.escaped:
                    plan["escaped"] |= {v.obj}         # at the top of a later turn the name may hold this record, under
                    new = True                         # the head's own value: so it is not apart from the others there
                guessed = top.num is not None and any(t.of == top.obj for t in self.tags(top.num))      # it claims nothing else
                fits = top.kind == "any" and (top.num is None or guessed or v.num is not None and self.tags(v.num) <= self.tags(top.num)) or \
                    top.kind == v.kind and v.tags <= top.tags and (v.num is None or self.tags(v.num) <= self.tags(top.num)) or \
                    top.kind == "int" and v.kind == "bool" and v.tags <= top.tags
                if not fits:
                    plan["names"][n] = (plan["names"][n] or []) + [v.but(items=None, const=None)]
                    new = True
            for obj, t in h.lens.items():
                got = b.lens.get(obj)
                if got == t or obj in plan["lens"] and got is not None and self.tags(got) <= self.tags(t):
                    continue
                new, base, extra = True, got, frozenset()
                while base is not None and base != t and len(base.parts) == 1:     # the same length, if some tags hold?
                    extra, base = extra | self.info[base.parts[0][0]][0], self.info[base.parts[0][0]][2]
                if got is not None and base == t:
                    plan["link"][obj] = plan["link"].get(obj, frozenset()) | extra
                else:
                    plan["lens"][obj] = plan["lens"].get(obj, frozenset()) | (self.tags(got) if got is not None else frozenset())
            gone = {key for key, tags in h.keys.items() if b.keys.get(key) != tags}
            lost = {key for key, v in h.attrs.items() if b.attrs.get(key) is not v}
            new |= bool(gone | lost)
            plan["gone"] |= gone
            plan["attrs"] |= lost
        return new

    def at(self, f, m, s):
        """A fact about the top of a turn, read in state s."""
        env = {}
        for a, (what, key) in m:
            v = s.lens.get(key) if what == "len" else s.env[key].num if key in s.env else None
            env[a] = v if v is not None else s.fresh("z", (), "a value that is not known")
        return f[0], f[1].put(env)

    def inv_goals(self, f, m, s, backs, origin):
        """What must be proved of a loop fact, wherever the candidate came from: it holds before the loop, and a turn
        keeps it. A candidate is only ever a guess; these goals, accepted by AnTT, are what makes it a fact."""
        return [Goal((self.at(f, m, q),), q.hyps, frozenset(), q.typed) for q in [s, *backs]]

    def screen(self, q, f, origin, entry=False):
        """The helper's opinion of a candidate in one state (entry: before the loop): it only saves work, and settles
        nothing."""
        return self.holds(q, f)

    def say(self, f, h):
        """A loop fact in words that formulas.parse reads again, over the names of the function; None if some unknown
        in it has no name."""
        names = {}
        for n, v in h.env.items():
            if n.startswith("#"):
                continue
            if v.num is not None and len(v.num.parts) == 1 and not v.num.const and v.num.parts[0][1] == 1:
                names.setdefault(v.num.parts[0][0], n)
            t = h.lens.get(v.obj) if v.obj else None
            if t is not None and len(t.parts) == 1 and not t.const and t.parts[0][1] == 1:
                names.setdefault(t.parts[0][0], f"len({n})")
        return formulas.show(f, names)

    def proposed(self, h, x):
        """Candidates from outside for this loop, as (formula, origin): suggested or borrowed texts over the function's
        names. One that cannot be read here is dropped."""
        out = []
        given = self.extra.get("formulas", {})
        for origin, text in [*given.get(x.at[0], ()), *given.get(None, ())]:       # for this loop, and for any loop
            def value(name, size):
                v = h.env.get(name)
                if v is None or name.startswith("#"):
                    return None
                return (h.length(v) if v.kind in SIZED | {"any"} else None) if size else h.number(v) if v.kind in ("int", "bool", "any") else None
            for f in formulas.parse(text, value) or ():
                out.append((f, origin))
        return out

    def invariants(self, s, x, seq, k, plan):
        """Facts of a few simple shapes that hold before the loop and after every turn, by the helper's opinion."""
        h, m = self.head(s, plan)
        plan["heads"] = [a for a, _ in m]
        start = {a: self.at(("le", atom(*a)), m, s)[1] for a, _ in m}
        known = [(a, t) for a, t in start.items() if not any(self.info.get(b, ("", "", ""))[1] == "a value that is not known" for b in t.atoms())]
        sizes = [t for obj, t in h.lens.items() if h.kind[obj] in SIZED | {"any"}][:8]
        out = []
        for a, t in known[:8]:
            y = atom(*a)
            out += [("le", t - y), ("le", y - t), ("le", -y), ("le", -y + 1), ("le", -y - 1)]
            out += [("le", y - n) for n in sizes if n != y]
        for i, (a, t) in enumerate(known[:6]):
            for b, u in known[i + 1:6]:
                out += [("eq", atom(*a) - atom(*b) - t + u), ("le", atom(*a) - atom(*b)), ("le", atom(*b) - atom(*a))]
        self.seen = []
        backs, _ = self.turn(h.copy(), x, seq, k)
        tops = set(plan["heads"])
        for q in backs:                            # what the loop's own condition compares, one step looser
            for f, _, origin in q.hyps[len(h.hyps):][:6]:
                if f[0] == "le" and f[1].atoms() & tops and all(a in tops or a in self.entry or a in {c for g in h.hyps for c in g[0][1].atoms()} or self.old(a, h) for a in f[1].atoms()):
                    out += [f, ("le", f[1] - 1)]
        out = [f for f in dict.fromkeys(out) if f[1].parts][:60]
        origin = dict.fromkeys(out, "auto")
        if self.extra.get("templates") and "templates" not in OFF:      # tried in this order, after the simple shapes
            counters = [atom(*a) for a, (what, n) in m if what == "name" and n.startswith("#")]
            for f in templates.candidates([(atom(*a), t) for a, t in known[:8]], sizes, counters):
                if f[1].parts and origin.setdefault(f, "template") == "template" and f not in out and len(out) < 110:
                    out.append(f)
        for f, where in self.proposed(h, x):
            if f[1].parts and f not in origin:
                origin[f] = where
                out.append(f)
        out = [f for f in out if self.screen(s, self.at(f, m, s), origin[f], True)]
        for _ in range(ROUNDS):
            if not out:
                break
            q = h.copy()
            q.hyps += tuple((f, frozenset(), ("inv", 0, i)) for i, f in enumerate(out))
            backs, _ = self.turn(q, x, seq, k)
            keep = [f for f in out if all(self.screen(b, self.at(f, m, b), origin[f]) for b in backs)]
            if len(keep) == len(out):
                return [(f, origin[f]) for f in out]
            out = keep
        return []

    def old(self, a, h):
        return a in self.info and any(a in t.atoms() for t in h.lens.values()) or any(v.num is not None and a in v.num.atoms() for v in h.env.values())

    def holds(self, s, f):
        return follows(s.hyps, f)

    def turn(self, h, x, seq, k):
        """(states after a turn, states after the loop)."""
        backs, exits, leave = [], [], []
        if seq is None:
            into = []
            for q, ok in self.cond(h, x.c):
                (into if ok else leave).append(q)
        else:
            into, leave = self.fetch(h, seq, h.env[k].num)
            into = [c for a, v in into for c in self.store(a, x.target, v)]
        out = self.block(self.few(into), x.body)
        backs = self.few(out.go + out.cont)
        if seq is not None:
            for b in backs:
                b.env[k] = V("int", num=h.env[k].num + 1, name="a counter")
        o = self.block(self.few(leave), x.orelse)
        return backs, o.go + out.brk

    def fetch(self, s, seq, k):
        """([(state, the next item)], [state where there is none]). k turns are over."""
        more, done = s, s.copy()
        if seq.kind == "range":
            a, b, c = seq.data
            if c.parts or not c.const:
                out = []                           # the step's sign decides which end is the first
                for q, up in self.split(more, c - 1, seq.tags):
                    if not up:
                        q.add("le", c + 1, seq.tags)
                    i = q.fresh("z", seq.tags, "a range's item")
                    q.add("le", a - i if up else i - a, seq.tags)
                    q.add("le", i - b + 1 if up else b - i + 1, seq.tags)
                    out.append((q, V("int", seq.tags, i, name="a range's item")))
                return out, [done]
            i = a + k * c.const
            more.add("le", (i - b + 1) if c.const > 0 else (b - i + 1), seq.tags)
            done.add("le", (b - i) if c.const > 0 else (i - b), seq.tags)
            return [(more, V("int", seq.tags, i, name="a range's item"))], [done]
        if seq.kind == "iter":
            how, parts, extra = seq.data
            if how == "enumerate":
                got, done_ = self.fetch(more, parts[0], k)
                return [(a, V("tuple", items=(V("int", seq.tags, extra + k, name="a counter"), v))) for a, v in got], done_
            if how == "zip":
                states = [(more, ())]
                for p in parts:
                    states = [(b, vs + (v,)) for a, vs in states for b, v in self.fetch(a, p, k)[0]]
                return [(a, V("tuple", items=vs)) for a, vs in states], [done]
            got, _ = self.fetch(more, parts[0], k)          # reversed: as many items, in another order
            return [(a, a.any("an item"))for a, _ in got], [done]
        n = more.length(seq)
        if seq.kind in ("any", "other"):
            self.operator(more, seq)
            self.operator(done, seq)
        if n is not None and seq.kind not in ("map", "set"):
            more.add("le", k - n + 1, seq.tags)
            done.add("le", done.length(seq) - k, seq.tags)
        v = self.item(more, seq)
        if seq.kind == "map" and v.key():
            more.keys[seq.obj, v.key()] = frozenset(seq.tags)
        return [(more, v)], [done]

    def item(self, s, seq):
        """Some item of a sequence."""
        name = f"an item of {seq.name}"
        if seq.ty is not None and seq.ty[0].item is not None and seq.kind in ("list", "tuple", "set"):
            return self.declared(s, seq.ty[0].item, seq.ty[1] | seq.tags, name)
        if seq.kind == "text":
            return s.new("text", Lin(1), seq.tags, name)
        if seq.kind == "bytes":
            v = s.new("int", tags=seq.tags, name=name)
            s.add("le", -v.num, seq.tags)
            s.add("le", v.num - 255, seq.tags)
            return v
        if seq.kind == "range":
            return s.new("int", tags=seq.tags, name=name)
        return s.any(name)

    # ---- targets
    def store(self, s, t, v):
        """The states after v is stored in t."""
        match t:
            case T.Name(id=n, where=w):
                if w in ("local", "shared") and n in self.shared or w == "local":
                    s.env[n] = v if v.name not in ("a new value", "a value") else v.but(name=n)
                if w != "local" or n in self.shared or n in self.seen_by:      # a module-level name, or one that a nested function sees
                    s.escape(v)
                s.attrs.pop(("module", n), None)
                return [s]
            case T.Attr(e=e, name=n):
                out = []
                for a, o in self.ev(s, e):
                    if not (self.f.me and o.data == ("self",) and n in self.f.me["data"]):
                        self.operator(a, o)        # a store may run code, unless the class says that it does not
                    a.escape(v)
                    for key in [key for key in a.attrs if key[1] == n]:
                        del a.attrs[key]
                    if o.obj:
                        a.attrs[o.obj, n] = v
                    out.append(a)
                return out
            case T.Field(e=e, name=n, cls=c):
                out = []
                for a, o in self.ev(s, e):
                    a.escape(v)                    # whoever holds the record holds the value
                    a.written(c, o.obj if o.kind == "ref" else None)
                    if o.kind == "ref":
                        a.attrs[o.obj, ("field", n, c)] = v
                    out.append(a)
                return out
            case T.Item(seq=e, i=i):
                return [b for a, (o, j) in self.many(s, (e, i)) for b in self.put(a, t, o, j, v)]
            case T.Cut(seq=e, parts=ps):
                out = []
                for a, vs in self.many(s, (e, *(p for p in ps if p))):
                    a.escape(v)
                    self.operator(a, *vs)
                    if vs[0].obj and vs[0].kind in ("list", "any"):
                        a.changed(vs[0], a.fresh("n", self.tags(a.length(vs[0])), f"the length of {vs[0].name}, after a slice was stored"))
                    out.append(a)
                return out
            case T.Make(items=ts):
                if v.kind == "tuple" and v.items is not None and len(v.items) == len(ts) and not any(isinstance(x, T.Star) for x in ts):
                    vs = v.items
                else:
                    self.operator(s, v)
                    stars = sum(isinstance(x, T.Star) for x in ts)
                    n = s.length(v) if v.kind in SIZED or v.kind == "any" else None
                    if n is not None:
                        s.add("le" if stars else "eq", Lin(len(ts) - stars) - n, v.tags, "after")
                    vs = [s.new("list", name="a starred target") if isinstance(x, T.Star) else self.item(s, v) for x in ts]
                states = [s]
                for x, y in zip(ts, vs):
                    states = [b for a in states for b in self.store(a, x.e if isinstance(x, T.Star) else x, y.but(name=show(x)) if isinstance(x, T.Name) else y)]
                return states
        self.operator(s, v)
        return [a for a, _ in self.ev(s, t)]

    def put(self, s, node, o, j, v):
        """o[j] = v"""
        s.escape(v)
        s.escape(j)
        if o.kind == "map":
            self.operator(s, o, j)
            if o.obj in self.known(s):
                s.changed(o, s.fresh("n", self.tags(s.lens[o.obj]), f"the length of {o.name}, after a key was stored"))
            if j.key():
                s.keys[o.obj, j.key()] = o.tags
            self.site("index", node).void.append(o.tags)
            return [s]
        self.operator(s, o, j)
        if o.kind == "any" and o.obj and j.kind in ("text", "bytes", "tuple") and "mapkeys" not in OFF:
            # a list refuses such a key with another error than this obligation's, and a map takes any key: so there is
            # no obligation, if o is one of the language's own containers. That is a guess, and it is listed
            guess = Tag("guess", f"{o.name}: a map or a sequence of the language itself", o.obj)
            self.site("index", node).void.append(o.tags | {guess})
        else:
            self.index(s, node, o, j)
        s.written()
        for obj in [obj for obj in s.lens if s.kind[obj] in ("map", "set") and obj in s.escaped]:
            s.lens[obj] = s.fresh("n", (), "the length of a map")      # o may be another name of it
        if o.kind == "any" and o.obj and j.key() and j.kind not in ("int", "bool", "any"):
            s.keys[o.obj, j.key()] = o.tags        # stored by a key that no sequence takes: if o is a map, it has it now
        return [s]

    def known(self, s):
        return s.lens

    def delete(self, s, t):
        match t:
            case T.Name(id=n):
                s.env.pop(n, None)
                return [s]
            case T.Make(items=ts):
                states = [s]
                for x in ts:
                    states = [b for a in states for b in self.delete(a, x)]
                return states
            case T.Item(seq=e, i=i):
                out = []
                for a, (o, j) in self.many(s, (e, i)):
                    self.operator(a, o, j)
                    self.index(a, t, o, j)
                    a.forget(under=frozenset({Tag("guess", f"{o.name}: a list or map of the language itself", o.obj)}), spare=o.obj) if o.kind == "any" else None
                    n = a.length(o)
                    if n is not None:
                        a.changed(o, n - 1 if o.kind == "list" else a.fresh("n", self.tags(n), f"the length of {o.name}, after an item was deleted"))
                    for key in [key for key in a.keys if key[0] == o.obj or key[0] in a.escaped]:
                        del a.keys[key]
                    out.append(a)
                return out
        out = []
        for a, _ in self.ev(s, t.seq if isinstance(t, T.Cut) else t.e if isinstance(t, T.Attr) else t):
            a.forget(everything=True)
            out.append(a)
        return out

    def aug(self, s, x, t, op, e):
        """t op= e: t is read once, then e, then t is stored. A list that is added to changes in place."""
        out = []
        if isinstance(t, T.Field):
            raise T.Unsupported("an Aug on a Field: the adapter writes the read and the store")
        reads = (t.seq, t.i) if isinstance(t, T.Item) else (t.e,) if isinstance(t, T.Attr) else ()
        for a, vs in self.many(s, reads):
            if isinstance(t, T.Item):
                olds = self.get(a, t, *vs)
            elif isinstance(t, T.Attr):
                olds = [(a, self.attr(a, vs[0], t))]
            else:
                olds = self.ev(a, t)
            for b, old in olds:
                for c, v in self.ev(b, e):
                    for d, new in self.binary(c, x, op, old, v):
                        if old.kind == "list" and op in ("add", "mul"):
                            d.changed(old, d.length(new))
                            new = old
                        elif old.kind in ("any", "map", "set"):
                            d.forget(under=frozenset({OPERATORS}) if old.kind == "any" else frozenset())
                            if old.obj in d.lens:          # x += y changes x itself if x is a list
                                d.changed(old, d.fresh("n", self.tags(d.lens[old.obj]), f"the length of {old.name}, after an assignment with an operator"))
                        if isinstance(t, T.Name):
                            out += self.store(d, t, new)
                        elif isinstance(t, T.Attr):
                            d.escape(new)
                            for key in [key for key in d.attrs if key[1] == t.name]:
                                del d.attrs[key]
                            if vs[0].obj:
                                d.attrs[vs[0].obj, t.name] = new
                            out.append(d)
                        else:
                            d.escape(new)
                            out.append(d)
        return out

    # ---- unknown code that only an operand of unknown type can bring in
    def operator(self, s, *vs):
        """An operator, test, attribute or iteration meets these values. One of unknown type may run any code."""
        if getattr(self.claims, "plain", False):   # the adapter knows every type, and all are the language's own (pyport/strict.py)
            return
        if any(v.kind not in SCALAR and v.kind not in ("range", "ref") for v in vs):
            s.forget(under=frozenset({OPERATORS}))

    # ---- expressions: every way to evaluate, with the state after it
    def many(self, s, es):
        out = [(s, ())]
        for e in es:
            out = [(b, vs + (v,)) for a, vs in out for b, v in self.ev(a, e)]
            if len(out) > self.cap:
                out = self.merge(out)
        return out

    def merge(self, out):
        """Too many ways: one state, and values that are only what all have in common."""
        s = self.meet([a for a, _ in out])
        vs = [v for _, v in out]
        if isinstance(vs[0], tuple):
            return [(s, tuple(c[0] if all(v is c[0] for v in c) else self.join(s, "a value", c) for c in zip(*vs)))]
        return [(s, vs[0] if all(v is vs[0] for v in vs) else self.join(s, "a value", vs))]

    def ev(self, s, e):
        self.step()
        out = self.ev1(s, e)
        return out if len(out) <= self.cap else self.merge(out)

    def ev1(self, s, e):
        match e:
            case T.Const(v=c):
                return [(s, self.const(s, c))]
            case T.Name():
                return [(s, self.name(s, e))]
            case T.Op(op=op, l=l, r=r):
                return [y for a, (p, q) in self.many(s, (l, r)) for y in self.binary(a, e, op, p, q)]
            case T.Un(op="not"):
                return [(a, V("bool", const=ok)) for a, ok in self.cond(s, e)]
            case T.Un(op=op, e=x):
                out = []
                for a, v in self.ev(s, x):
                    self.operator(a, v)
                    n = a.number(v)
                    n = None if n is None else -n if op == "neg" else -n - 1 if op == "inv" else n
                    out.append((a, V("int" if v.kind in ("int", "bool") else "any" if v.kind == "any" else v.kind, v.tags, n, name=v.name)
                                if n is not None and v.kind != "any" else self.opaque(a, v, n)))
                return out
            case T.Cmp() | T.Logic() | T.IsKind() | T.Prim(op="truth" | "isnone") if not isinstance(e, T.Logic):
                return [(a, V("bool", const=ok)) for a, ok in self.cond(s, e)]
            case T.Logic(op=op, items=items):
                todo, out = [s], []
                for i, x in enumerate(items):
                    nxt = []
                    for a in todo:
                        for b, v in self.ev(a, x):
                            if i == len(items) - 1:
                                out.append((b, v))
                                continue
                            for c, ok in self.truth(b, v):
                                if ok == (op == "or_value"):
                                    out.append((c, v))
                                else:
                                    nxt.append(c)
                    todo = self.few(nxt)
                return out
            case T.Choose(c=c, a=x, b=y):
                return [z for q, ok in self.cond(s, c) for z in self.ev(q, x if ok else y)]
            case T.Item(seq=x, i=i):
                return [y for a, (o, j) in self.many(s, (x, i)) for y in self.get(a, e, o, j)]
            case T.Wrap():
                return [y for a, v in self.ev(s, e.e) for y in self.wrap(a, e, v)]
            case T.Fits():
                return [(a, self.fits(a, e, v)) for a, v in self.ev(s, e.e)]
            case refine.Meets():
                return [(a, self.meets(a, e, v)) for a, v in self.ev(s, e.e)]
            case refine.Never():
                return [(s, self.never(s, e))]
            case refine.Known():
                return [(a, self.as_declared(a, e, v)) for a, v in self.ev(s, e.e)]
            case T.Cut(seq=x, parts=ps):
                return [y for a, vs in self.many(s, (x, *(p for p in ps if p))) for y in self.cut(a, ps, vs)]
            case T.Reslice(seq=x, lo=lo, hi=hi, max=top):
                return [self.reslice(a, e, vs) for a, vs in self.many(s, (x, *(p for p in (lo, hi, top) if p is not None)))]
            case T.Make(kind=kind, items=items):
                return [(a, self.made(a, kind, items, vs)) for a, vs in self.many(s, [x.e if isinstance(x, T.Star) else x for x in items])]
            case T.Star(e=x):
                return self.ev(s, x)
            case T.Attr(e=x):
                return [(a, self.attr(a, v, e)) for a, v in self.ev(s, x)]
            case T.Record(items=items):
                return [(a, self.record(a, e, vs)) for a, vs in self.many(s, items)]
            case T.Field(e=x):
                return [(a, self.field(a, o, e)) for a, o in self.ev(s, x)]
            case T.Ref(e=x):
                return self.ev(s, x)
            case T.NonNil(e=x):
                return [(a, self.nonnil(a, e, v)) for a, v in self.ev(s, x)]
            case T.Prim():
                return self.prim(s, e)
            case T.Apply(sig=sig, args=xs, shown=shown):
                out = []
                for a, vs in self.many(s, xs):
                    self.operator(a, *vs)
                    out.append((a, self.result(a, sig, vs[0] if vs else None, shown)))
                return out
            case T.Method(e=x, name=n, args=xs):
                return [(a, self.method(a, e, vs[0], vs[1:])) for a, vs in self.many(s, (x, *xs))]
            case T.Walrus(name=n, e=x):
                out = []
                for a, v in self.ev(s, x):
                    a.env[n] = v
                    out.append((a, v))
                return out
            case T.Comp():
                return self.comp(s, e)
            case T.Later(reads=rs, names=names):
                out = []
                for a, vs in self.many(s, rs):
                    for v in vs:
                        a.escape(v)
                    for n in names:
                        if n in a.env:
                            a.escape(a.env[n])
                    self.seen_by.update(names)
                    out.append((a, V("other", name="a nested function")))
                self.later(e)
                return out
            case T.Typed(e=x, claim=claim):
                out = []
                for a, v in self.ev(s, x):
                    ty, tags = claim[0], {Tag(c, t) for c, t in claim[1]}
                    if v.kind == "any" and v.ty is None and ty.known():      # what is known of a value beats a declaration
                        memo = ("typed", v.obj)                # the same value read again is the same declared value
                        if not v.obj or memo not in a.attrs:
                            w = self.declared(a, ty, v.tags | tags, v.name)
                            if not v.obj:
                                out.append((a, w))
                                continue
                            a.attrs[memo] = w
                        v = a.attrs[memo]
                    elif v.ty is None and v.kind == ty.kind and not ty.opt and v.kind in ("list", "tuple", "set", "map", "other") and v.items is None:
                        v = v.but(ty=(ty, frozenset(tags)))
                        if ty.cls and not v.obj:
                            v = self.declared(a, ty, v.tags | tags, v.name)
                    out.append((a, v))
                return out
            case T.Unknown(reads=rs, why=why, shown=shown):
                out = []
                for a, vs in self.many(s, rs):
                    for v in vs:
                        a.escape(v)
                    claim = e.claim
                    if claim is not None and claim[0] == "member":        # a method of the first value, if a declaration has it
                        got = self.claimed(vs[0], claim[1]) if vs else None
                        claim = (got[1], got[2]) if got and got[0] == "method" else None
                    elif claim is not None:
                        claim = claim[0], {Tag(c, t) for c, t in claim[1]}
                    a.forget()
                    out.append((a, self.declared(a, *claim, shown) if claim else a.any(shown)))
                return out
            case T.Call(fn=fn, reads=rs, shown=shown, assumes=assumes):
                face = self.context.result(fn) if self.context is not None else None
                out = []
                for a, vs in self.many(s, rs):
                    for v in vs:
                        a.escape(v)
                    boundary.calling(self, a, e, vs)      # what the callee asks of its callers, in the state of the call
                    a.forget()                     # what the call does is not known: only what it gives back
                    claim = e.claim                # a declared result is used unless the interface knows without a guess
                    if claim is not None and not (face is not None and face.known() and not {c for c, _ in face.assumes} & GUESSED):
                        tags = boundary.claim_tags(self, claim[1], ("result", fn, claim[0])) | {Tag(c, t) for c, t in assumes}
                        out.append((a, self.declared(a, claim[0], tags, shown)))
                        continue
                    out.append((a, boundary.known_as(self, self.called(a, face, shown, assumes), claim, fn)))
                return out
        raise TypeError(f"{type(e).__name__} is no expression of the checking tree")

    def called(self, s, face, shown, assumes=()):
        """The result of a call of a unit of the project, as its interface says, with the callee's assumptions."""
        if face is not None and face.status == "not tried":
            return s.any(f"{shown}, whose interface was not tried ({face.why})")
        if face is None or not face.known():
            return s.any(shown)
        tags = frozenset(Tag(c, t) for c, t in (*face.assumes, *assumes))
        if face.kind in ("none", "other"):
            return V(face.kind, tags, name=shown)
        v = self.result(s, face.sig(), None, shown, tags)
        if not face.fresh:                         # others may hold it, and change it
            s.escape(v)
        return v

    def opaque(self, s, v, n):
        """The result of an operator on a value of unknown type; a number if the value is one."""
        out = s.any(v.name)
        if n is not None:
            out.num = n
        return out

    def const(self, s, c):
        if isinstance(c, bool):
            return V("bool", const=c, name=repr(c))
        if isinstance(c, int):
            return V("int", num=Lin(c), const=c, name="a number")
        if c is None:
            return V("none", name="none")
        if isinstance(c, float):
            return V("float", const=c, name="a number")
        if isinstance(c, (str, bytes)):
            return s.new("text" if isinstance(c, str) else "bytes", const=c, name="a literal")
        return V("other", name="a literal")

    def name(self, s, e):
        n = e.id
        if e.where in ("local", "shared") and n in s.env:
            return s.env[n]
        if e.where == "builtin":
            return V("other", name=n)
        if e.where == "global":
            if ("module", n) not in s.attrs:
                s.attrs["module", n] = self.module_level(s, n)
            return s.attrs["module", n]
        v = s.any(n)
        if e.where == "local" and not self.later_depth:
            s.env[n] = v
        return v

    later_depth = 0

    def module_level(self, s, n):
        got = self.f.constants.get(n)
        if got is None:
            return s.any(n)
        tags = {Tag("name", f"the module-level name {n} keeps its value")}
        kind, data = got
        if kind == "int":
            return V("int", tags, s.linked(Lin(data), tags, n), name=n)
        if kind in ("none", "float", "bool"):
            return V(kind, tags, const=data, name=n)
        if kind == "map" and isinstance(data, tuple):      # a map that the adapter found to be changed nowhere: (length, keys, why)
            if "mapkeys" in OFF:
                data = data[0]
            else:
                tags |= {Tag(c, t) for c, t in data[2]}
                v = s.new("map", tags=tags, name=n)
                s.lens[v.obj] = s.linked(Lin(data[0]), tags, f"the length of {n}")
                for key in data[1]:
                    s.keys[v.obj, tuple(key)] = frozenset(tags)
                return v                               # not escaped: no code that is seen or unseen changes it, by the claim
        v = s.new(kind, tags=tags, name=n)
        s.lens[v.obj] = s.linked(Lin(data), tags, f"the length of {n}")
        s.escape(v)
        return v

    def attr(self, s, o, e):
        fact = self.f.me["attrs"].get(e.name) if self.f.me and o.data == ("self",) else None
        if fact is not None:                       # an attribute of the receiver whose class says what it holds
            key = (o.obj, e.name)
            if key not in s.attrs:
                s.attrs[key] = self.held(s, fact, f"{o.name}.{e.name}", o.tags)
            return s.attrs[key]
        got = self.claimed(o, e.name)
        if got and got[0] == "attr":               # a plain attribute by its declaration: reading it runs no code
            key = (o.obj, e.name)
            if key not in s.attrs:
                s.attrs[key] = self.declared(s, got[1], got[2], f"{o.name}.{e.name}")
            return s.attrs[key]
        self.operator(s, o)
        if got and got[0] == "property":
            s.forget()
            return self.declared(s, got[1], got[2], f"{o.name}.{e.name}")
        key = (o.obj, e.name)
        if o.obj and key not in s.attrs:
            s.attrs[key] = s.any(f"{o.name}.{e.name}")
        return s.attrs[key] if o.obj else s.any(show(e))

    def record(self, s, e, vs):
        """A new record. What its fields hold may be reached by whoever gets the record later: it escapes now."""
        v = s.ref(show(e), fresh=True)
        for (name, cls), x in zip(e.fields, vs, strict=True):
            s.escape(x)
            s.attrs[v.obj, ("field", name, cls)] = x
        return v

    def field(self, s, o, e):
        """A read of a field. What it holds is known from the last store, or new: then nothing is known of it but its
        kind, and the same again at the next read, until a store or unseen code may have changed it."""
        if o.kind != "ref":
            return self.content(s, o, e)
        key = (o.obj, ("field", e.name, e.cls))
        if key not in s.attrs:
            s.attrs[key] = self.content(s, o, e)
        return s.attrs[key]

    def content(self, s, o, e):
        name = show(e)
        if e.kind == "record":                     # a record held by value inside another: never nil
            v = s.ref(name, o.tags)
            s.add("le", -v.num + 1, o.tags)
            return v
        v = s.new(e.kind, tags=o.tags, name=name)
        s.escape(v)
        return v

    def nonnil(self, s, e, v):
        """Obligation of kind nil: the reference v points to a record. The value is v; past this point it is not nil."""
        if self.lang.errors.get("nil") is None:
            raise T.Unsupported(f"a NonNil node in {self.lang.name}, where that never fails")
        if v.kind == "ref":
            self.goal(s, "nil", e, [("ne", v.num)], v.tags)
            return v
        if v.kind == "none":
            self.goal(s, "nil", e, [("ne", Lin(0))], v.tags)
            return s.ref(v.name, v.tags)
        self.site("nil", e).stuck.append("the value is no reference")
        return v

    def held(self, s, fact, name, tags):
        """A value of an attribute as the class's facts say; others may hold it too."""
        kind, length, assumes = fact
        tags = frozenset(tags) | {Tag(c, t) for c, t in assumes}
        if kind == "tuple" and length is not None:
            v = s.new("tuple", items=tuple(s.any(f"an item of {name}") for _ in range(length)), tags=tags, name=name)
        elif kind in ("none", "other", "float", "bool"):
            return V(kind, tags, name=name)
        else:
            v = s.new(kind, tags=tags, name=name)
            if kind in SIZED and length is not None:
                s.lens[v.obj] = Lin(length)
        s.escape(v)
        return v

    def made(self, s, kind, items, vs):
        for v in vs:
            s.escape(v)
        stars = [v for x, v in zip(items, vs) if isinstance(x, T.Star)]
        if stars:
            self.operator(s, *stars)
            n = None
            if kind in ("list", "tuple") and all(v.kind in SIZED for v in stars):
                n = Lin(len(vs) - len(stars))
                for v in stars:
                    n += s.length(v)
            v = s.new(kind)
            if kind in ("list", "tuple"):
                s.add("le", (Lin(len(vs) - len(stars)) if n is None else n) - s.lens[v.obj])
            i = 0
            while kind == "map" and i < len(items):      # a spread adds keys, and removes none
                if isinstance(items[i], T.Star):
                    i += 1
                    continue
                if vs[i].key():
                    s.keys[v.obj, vs[i].key()] = frozenset()
                i += 2
            return v
        if kind == "text":
            self.operator(s, *vs)
            return s.new("text")
        if kind == "tuple":
            return s.new("tuple", items=tuple(vs))
        if kind == "list":
            return s.new("list", Lin(len(vs)))
        self.operator(s, *vs)
        v = s.new(kind)
        if kind == "map":
            for k in vs[::2]:
                if k.key():
                    s.keys[v.obj, k.key()] = frozenset()
        return v

    def result(self, s, sig, me, shown, tags=frozenset()):
        """A value as the trusted list describes it."""
        n = s.length(me) if me is not None and "self" in sig.length + sig.value else None
        lim = lambda x: n if x == "self" else None if x is None else lin(x)
        v = s.new(sig.result, tags=tags, name=shown)
        if v.kind == "tuple" and sig.length[0] == sig.length[1]:
            return s.new("tuple", items=tuple(s.any(f"an item of {shown}", tags=tags) for _ in range(sig.length[0])), tags=tags, name=shown)
        low, high = map(lim, sig.value if v.kind == "int" else sig.length)
        t = v.num if v.kind == "int" else s.lens.get(v.obj)
        if t is not None:
            if low is not None:
                s.add("le", low - t, tags)
            if high is not None:
                s.add("le", t - high, tags)
        return v

    def method(self, s, e, o, args):
        table, shown = self.lang.methods, show(e)
        sig, tags = table.get((o.kind, e.name)), o.tags
        if sig is None and o.kind == "any" and e.name in self.lang.only:
            kinds = self.lang.only[e.name]
            tags = o.tags | {Tag("method", f"{o.name}: {' or '.join(kinds)}, since it has a method {e.name}", o.obj, kinds)}
            sig = table[kinds[0], e.name]
            s.forget(under=frozenset(tags), spare=o.obj)
            if len(kinds) > 1 and sig.result in kinds:
                v = s.any(shown, tags=tags)
                v.num = None
                if sig.length[1] == "self":
                    s.add("le", s.length(v) - s.length(o), tags)
                return v
            if sig.change is not None:
                for v in args:
                    s.escape(v)
                n = s.length(o)
                new = n + sig.change[1] if sig.change[0] == "by" else s.fresh("n", self.tags(n), f"the length of {o.name}")
                if sig.change[0] == "more":
                    s.add("le", n - new, tags)
                s.changed(o, s.linked(new, tags))
                return V("none", tags)
        if sig is None:
            got = self.claimed(o, e.name)
            s.escape(o)
            for v in args:
                s.escape(v)
            s.forget()
            if got and got[0] == "method":
                return self.declared(s, got[1], got[2], shown)
            return s.any(shown)
        self.operator(s, o if o.kind in ("list", "tuple", "map", "set") else V("none"), *args)
        if sig.keeps:
            for v in args:
                s.escape(v)
        out = self.result(s, sig, o, shown, frozenset(tags))
        if sig.change is not None:
            how, n = sig.change, s.length(o)
            if n is not None:
                new = n + how[1] if how[0] == "by" else Lin(how[1]) if how[0] == "to" else s.fresh("n", self.tags(n), f"the length of {o.name}")
                if how[0] == "more":
                    s.add("le", n - new, tags)
                if how[0] == "by" and how[1] < 0:
                    s.add("le", Lin(-how[1]) - n, tags, "after")
                s.changed(o, new)
            if how[0] != "more":
                for key in [key for key in s.keys if key[0] == o.obj or key[0] in s.escaped]:
                    del s.keys[key]
        if sig.key and args and args[0].key() and o.obj:
            s.keys[o.obj, args[0].key()] = frozenset(tags)     # the first argument is a key of the receiver now
        return out

    def prim(self, s, e):
        op, out = e.op, []
        for a, vs in self.many(s, e.args):
            v = vs[0]
            if op != "range":
                self.operator(a, *(x for x in vs if op not in ("len", "copy", "enumerate", "zip", "reversed", "cap", "append") or x.kind in ("any", "other")))
            if op == "len":
                n = a.length(v)
                out.append((a, V("int", v.tags, n, name=f"the length of {v.name}") if n is not None else self.positive(a, f"the length of {v.name}")))
            elif op == "range":
                nums = [a.number(x) for x in vs]
                self.operator(a, *vs)
                tags = frozenset().union(*(x.tags for x in vs))
                if None in nums:
                    out.append((a, a.any("a range")))
                    continue
                lo, hi, st = (Lin(0), nums[0], Lin(1)) if len(nums) == 1 else (*nums, Lin(1))[:3]
                self.count += 1
                out += [(b, V("range", tags, obj=self.count, data=(lo, hi, st), name="a range")) for b in self.range_length(a, lo, hi, st, tags, self.count)]
            elif op in ("enumerate", "zip", "reversed"):
                start = a.number(vs[1]) if op == "enumerate" and len(vs) > 1 else Lin(0)
                if op == "enumerate":
                    tags = vs[1].tags if len(vs) > 1 else frozenset()
                    parts = (v,)
                    if start is None:
                        start = a.fresh("z", (), "a start value")
                else:
                    tags, parts = frozenset(), vs
                if op == "reversed" and v.kind == "range" and not v.data[2].parts and abs(v.data[2].const) == 1:
                    lo, hi, st = v.data                    # over an empty range this is wrong by the gap, so ask for lo <= hi
                    for b, ok in self.split(a, (hi - lo) * st.const, v.tags):
                        out.append((b, v.but(data=(hi - st.const, lo - st.const, -st) if ok else (Lin(0), Lin(0), Lin(1)))))
                    continue
                if any(p.kind in ("map", "set") for p in parts) and op != "enumerate":
                    out.append((a, a.any("an iterator")))
                else:
                    out.append((a, V("iter", tags, data=(op, parts, start), name="an iterator")))
            elif op in ("min", "max", "abs"):
                p = a.number(v)
                q = -p if op == "abs" and p is not None else a.number(vs[1]) if op != "abs" else None
                if p is None or q is None:
                    out.append((a, a.any(f"the result of {op}()") if op != "abs" or v.kind != "float" else V("float")))
                    continue
                tags = v.tags | vs[-1].tags
                kind = "int" if all(x.kind in ("int", "bool") for x in vs) else "any"
                for b, ok in self.split(a, (p - q) if op != "min" else (q - p), tags):      # ok: the first is the answer
                    w = p if ok else q
                    out.append((b, V("int", tags, w, name=f"the result of {op}()") if kind == "int" else self.opaque(b, v.but(name=f"the result of {op}()"), w)))
            elif op == "int":
                n = a.number(v) if v.kind in ("int", "bool") else None
                out.append((a, V("int", v.tags, n, name=v.name) if n is not None else a.new("int", name="the result of int()")))
            elif op == "cap":                                # nothing is known of a capacity but that the length fits
                out.append((a, self.capacity(a, v)))
            elif op == "append":                             # a new list; what it shares with v is items, which are not followed
                n, tags = a.length(v) if v.kind == "list" else None, v.tags
                a.written()                                  # it may write into the room behind v, which others may hold
                for x, w in zip(e.args[1:], vs[1:]):
                    a.escape(w)
                    more = Lin(1) if not isinstance(x, T.Star) else a.length(w) if w.kind in SIZED else None
                    n, tags = (None if n is None or more is None else n + more), tags | w.tags
                out.append((a, a.new("list", n, tags if n is not None else (), name=f"{v.name} with more items")))
            elif op == "copy":
                n = a.length(v) if v.kind in SIZED else None
                if v.kind == "any":                          # it may be an iterator, which has no length: only a link to one
                    had = a.length(v)
                    n = a.fresh("n", v.tags, f"the length of a copy of {v.name}", had)
                    a.add("eq", n - had, self.tags(had) | {OPERATORS}, "link")
                w = a.new(e.data, n, v.tags if n is not None else (), name=f"a copy of {v.name}")      # with no length taken from v, nothing of v is used
                out.append((a, w))
            else:
                raise T.Unsupported(f"primitive {op}")
        return out

    def capacity(self, s, v):
        """How far v may be resliced: a number that is new at every use, and not below the length."""
        n = s.length(v) if v.kind in SIZED else None
        t = s.fresh("n", v.tags, f"the capacity of {v.name}")
        if n is not None:
            s.add("le", n - t, v.tags)
        return V("int", v.tags, t, name=f"the capacity of {v.name}")

    def reslice(self, s, e, vs):
        """Go's o[lo:hi:max]. Obligation (index): 0 <= lo <= hi <= max <= cap(o), where a bound that is left out is
        0, len(o), cap(o); a text or bytes has its length for a capacity. The result is hi - lo long."""
        o, rest = vs[0], iter(vs[1:])
        lo, hi, top = (next(rest) if p is not None else None for p in (e.lo, e.hi, e.max))
        given = [v for v in (lo, hi, top) if v is not None]
        if o.kind not in ("list", "bytes", "text") or any(v.kind not in ("int", "bool") for v in given) or top is not None and o.kind != "list":
            self.operator(s, *vs)
            self.site("index", e).stuck.append("a part of a value that is no list, bytes or text, or a bound that is no number")
            return s, s.any(f"a part of {o.name}")
        size, tags = s.length(o), o.tags.union(*(v.tags for v in given))
        a = s.number(lo) if lo is not None else Lin(0)
        b = s.number(hi) if hi is not None else size
        goals = [("le", -a), ("le", a - b)]
        if o.kind != "list":
            goals += [("le", b - size)] if hi is not None else []
        elif top is not None:
            c = s.number(top)
            goals += [("le", b - c), ("le", c - self.capacity(s, o).num)]
        elif hi is not None:
            goals.append(("le", b - self.capacity(s, o).num))
        self.goal(s, "index", e, goals, tags)
        n = b - a
        return s, s.new(o.kind, n, tags | self.tags(n), f"a part of {o.name}")

    def positive(self, s, name):
        return V("int", num=s.fresh("n", (), name), name=name)

    def range_length(self, s, lo, hi, st, tags, obj):
        s.kind[obj] = "range"
        if st.parts or not st.const:
            s.lens[obj] = s.fresh("n", tags, "the length of a range")
            return [s]
        n = hi - lo if st.const > 0 else lo - hi
        c = abs(st.const)
        s.lens[obj] = s.fresh("n", tags, "the length of a range")
        if c == 1 and n.parts:
            return [s]                             # exact only after a split; a loop does not need it
        if not n.parts:
            s.lens[obj] = Lin(max(0, (n.const + c - 1) // c))
        return [s]

    def split(self, s, t, tags=()):
        """[(state with t >= 0, True), (state with t < 0, False)]; one of them if t is a number."""
        if not t.parts:
            return [(s, t.const >= 0)]
        a, b = s, s.copy()
        a.add("le", -t, tags)
        b.add("le", t + 1, tags)
        return [(a, True), (b, False)]

    # ---- operators
    def binary(self, s, e, op, a, b):
        self.operator(s, a, b)
        tags = a.tags | b.tags
        if op in ("truncdiv", "truncmod") and self.lang.division != "trunc":
            raise T.Unsupported(f"operator {op} in {self.lang.name}, whose division is {self.lang.division}")
        if op in T.DIVISIONS:
            void = self.divide(s, e, op, a, b)
            if void:
                return [(s, s.new(a.kind, tags=a.tags))]
        elif op in T.SHIFTS:
            self.shift(s, e, a, b)
        elif op not in T.ARITH:
            raise T.Unsupported(f"operator {op}")
        p, q = s.number(a), s.number(b)
        if op == "mul":                            # a sequence and a number
            for x, n in ((a, q), (b, p)):
                if x.kind in ("list", "tuple", "text", "bytes") and n is not None:
                    size, out = s.length(x), []
                    for c, ok in self.split(s, n, tags):
                        if ok and size.parts and n.parts:
                            v = c.new(x.kind, tags=tags)
                        else:
                            v = c.new(x.kind, (make("mul", size, n) if ok else Lin(0)), tags)
                        for y in x.items or ():
                            c.escape(y)
                        out.append((c, v))
                    return out
        if op == "add" and (a.kind in SIZED or b.kind in SIZED):
            kind = a.kind if a.kind in SIZED else b.kind
            other = b if a.kind in SIZED else a
            if other.kind in (kind, "any") and kind != "range":
                n = s.length(a) + s.length(b)
                v = s.new(kind, n, tags | self.tags(n))
                if a.items is not None and b.items is not None:
                    v = s.new("tuple", items=a.items + b.items, tags=tags)
                return [(s, v)]
        if "float" in (a.kind, b.kind) and {a.kind, b.kind} <= {"int", "bool", "float", "any"} or op == "truediv" and {a.kind, b.kind} <= {"int", "bool"}:
            return [(s, V("float", tags))]
        if p is None or q is None or op in ("truediv", "matmul"):
            return [(s, s.any("the result of an operator"))]
        ints = {a.kind, b.kind} <= {"int", "bool"}
        if op in ("truncdiv", "truncmod") and self.refined and ints and not q.parts and q.const > 0:
            if follows(s.hyps, ("le", -p)):        # known to be zero or more: one path, and that it is so is judged with the divisor
                self.site("divisor", e).goals.append(Goal((("le", -p),), s.hyps, frozenset(tags), s.typed))
                return [(s, V("int", tags, self.arith(s, op.replace("trunc", "floor"), p, q), name=f"the result of {op}"))]
            out = []                               # by a positive constant: from zero up it is the division that rounds down,
            for c, up in self.split(s, p, tags):   # and below zero the result lies from the dividend up to zero
                t = self.arith(c, op.replace("trunc", "floor"), p, q) if up else c.fresh("z", self.tags(p) | tags, f"the result of {op}")
                if not up:
                    c.add("le", p - t, tags)
                    c.add("le", t, tags)
                    if op == "truncmod":
                        c.add("le", Lin(1) - q - t, tags)
                out.append((c, V("int", tags, t, name=f"the result of {op}")))
            return out
        t = self.arith(s, op, p, q)
        if t is None:
            t = s.fresh("z", self.tags(p) | self.tags(q) | tags, f"the result of {op}")
        if ints:
            return [(s, V("int", tags, t, name=f"the result of {op}"))]
        return [(s, self.opaque(s, V("any", name="the result of an operator"), t))]

    def arith(self, s, op, p, q):
        """The number, as a term that AnTT's side can say too, or None."""
        if op == "add":
            return p + q
        if op == "sub":
            return p - q
        if op == "mul":
            return make("mul", p, q)
        if op in ("floordiv", "floormod"):
            return make("quot" if op == "floordiv" else "rem", p, q)
        small = not q.parts and 0 <= q.const <= 64
        if op == "shl" and small:
            return p * 2 ** q.const
        if op == "ashr" and small:
            return make("quot", p, Lin(2 ** q.const))
        if op == "pow" and small and not p.parts and abs(p.const) <= 2 ** 16:
            return Lin(p.const ** q.const)
        if op == "bitand":
            for x, m in ((p, q), (q, p)):
                if not m.parts and m.const >= 0:
                    return make("and", x, m)
        return None

    def guess(self, v):
        """What must be assumed for v to be a number."""
        return self.tags(v.num) if v.kind == "any" and v.num is not None else v.tags

    def divide(self, s, e, op, a, b):
        """Obligation: the divisor is not zero. True if this is no division at all. The dividend only has to be a
        number of some kind, so that is all that is assumed of it."""
        site = self.site("divisor", e)
        over = a.tags | ({Tag("guess", f"{a.name}: a number", a.obj, ("int", "bool", "float"))} if a.kind == "any" else set())
        if op == "floormod" and a.kind in ("text", "bytes") and self.lang.text_mod == "format":
            site.void.append(a.tags)
            return True
        if a.kind not in ("int", "bool", "float", "any") or a.kind == "any" and a.num is None:
            site.stuck.append(f"the dividend is no number but {a.kind if a.kind != 'any' else a.name}")
        elif b.kind == "float" and b.const is not None and b.const == b.const and abs(b.const) != float("inf"):
            self.goal(s, "divisor", e, [("ne", Lin(b.const.as_integer_ratio()[0]))], over | b.tags)
        elif b.kind == "float":
            site.stuck.append("the divisor is a float")
        elif b.kind not in ("int", "bool", "any") or b.kind == "any" and b.num is None:
            site.stuck.append("the divisor is no number" if op != "floormod" or a.kind != "any" else "% on a value that may be a text to format")
        else:
            self.goal(s, "divisor", e, [("ne", s.number(b))], over | b.tags)
        return False

    def wrap(self, s, e, v):
        """A fixed-width result: v itself where it fits, else some number of the width. Sound for any v."""
        lo, hi = (-(1 << (e.bits - 1)), (1 << (e.bits - 1)) - 1) if e.signed else (0, (1 << e.bits) - 1)
        n = s.number(v) if v.kind in ("int", "bool") else None
        if n is not None and not n.parts:
            c = n.const & ((1 << e.bits) - 1)
            c = c - (1 << e.bits) if e.signed and c > hi else c
            return [(s, V("int", v.tags, Lin(c), name=v.name))]
        out = []
        if n is not None:
            for a, above in self.split(s, n - Lin(lo), v.tags):            # n >= lo ?
                if not above:
                    out.append((a, "under"))
                    continue
                for b, below in self.split(a, Lin(hi) - n, v.tags):        # n <= hi ?
                    out.append((b, v if below else "over"))
        else:
            self.operator(s, v)
            out.append((s, None))
        done = []
        for a, w in out:
            if not isinstance(w, V):
                t = a.fresh("z", v.tags, f"{v.name}, wrapped to {e.bits} bits")
                a.add("le", Lin(lo) - t, v.tags)
                a.add("le", t - Lin(hi), v.tags)
                if n is not None and self.refined:
                    # the sum of two facts of this path. It names both numbers, so that a path which cannot be taken is seen
                    # to be one in a goal about the new number (linear.relevant looks only at facts that share a number)
                    a.add("le", n + t - Lin(lo + hi - 1) if w == "under" else Lin(lo + hi + 1) - n - t, v.tags)
                w = V("int", v.tags, t, name=f"{v.name}, wrapped")
            done.append((a, w))
        return done

    def fits(self, s, e, v):
        """Obligation of kind e.kind: v lies in the width. The value is v; past this point it is known to fit."""
        if e.kind not in T.OBLIGATIONS or self.lang.errors.get(e.kind) is None:
            raise T.Unsupported(f"a Fits node of kind {e.kind} in {self.lang.name}, where that never fails")
        lo, hi = (-(1 << (e.bits - 1)), (1 << (e.bits - 1)) - 1) if e.signed else (0, (1 << e.bits) - 1)
        n = s.number(v) if v.kind in ("int", "bool") else None
        if n is None:
            self.operator(s, v)
            self.site(e.kind, e).stuck.append("the value is no number")
            return v
        self.goal(s, e.kind, e, [("le", Lin(lo) - n), ("le", n - Lin(hi))], v.tags)
        return v

    def meets(self, s, e, v):
        """Obligation of kind type: v meets the condition of its declared type. Nothing stops if it does not, so what
        follows from it later rests on the declaration."""
        n = s.number(v) if v.kind in ("int", "bool") else None
        site = self.site("type", e)
        if n is None:
            self.operator(s, v)
            site.stuck.append("the value is no number")
            return v
        site.goals.append(Goal(tuple(refine.formula(op, n, Lin(c)) for op, c in e.conds), s.hyps, frozenset(v.tags), s.typed))
        if not n.parts:                            # a constant: the type adds nothing, and one that breaks it would hide what comes after
            return v
        return self.as_declared(s, e, v, "asked")

    def never(self, s, e):
        """Obligation of kind panic: this path cannot be taken. The goal is the opposite of one of the path's own facts,
        which follows only if they contradict each other."""
        no = {"le": lambda t: ("le", Lin(1) - t), "eq": lambda t: ("ne", t), "ne": lambda t: ("eq", t)}
        goals = [no[k](t) for (k, t), *_ in reversed(s.hyps) if k in no]
        goal = next((g for g in goals if follows(s.hyps, g)), None)
        if goal is None:
            self.site("panic", e).stuck.append("this place can be reached")
        else:
            self.site("panic", e).goals.append(Goal((goal,), s.hyps, frozenset(), s.typed))
        return V("none")

    def as_declared(self, s, e, v, why="type"):
        """v is of a declared type with a condition. What rests on that carries the declaration as an assumption."""
        n = s.number(v) if v.kind in ("int", "bool") else None
        if n is not None:
            tags = frozenset(v.tags) | {Tag(*refine.claim(e.name, e.conds, v.name or "a value"))}
            for op, c in e.conds:
                s.add(*refine.formula(op, n, Lin(c)), tags, why)
        return v

    def shift(self, s, e, a, b):
        """Obligation: the count is not negative. None in a language whose adapter masks the count."""
        if self.lang.errors.get("shift") is None:
            return
        n = s.number(b)
        if a.kind not in ("int", "bool", "any") or n is None:
            self.site("shift", e).stuck.append("an operand is no number")
        else:
            self.goal(s, "shift", e, [("le", -n)], self.guess(a) | b.tags)

    def get(self, s, e, o, j):
        """o[j]"""
        self.operator(s, o if o.kind in ("map", "any", "other", "set") else V("none"), j if o.kind in ("map", "any") else V("none"))
        self.index(s, e, o, j)
        if o.kind == "tuple" and o.items is not None and j.num is not None and not j.num.parts and -len(o.items) <= j.num.const < len(o.items):
            return [(s, o.items[j.num.const])]
        if o.kind == "range":
            return [(s, s.new("int", tags=o.tags, name="an item of a range"))]
        if o.kind == "map" and o.ty is not None and o.ty[0].item is not None:
            return [(s, self.declared(s, o.ty[0].item, o.ty[1] | o.tags, show(e)))]
        return [(s, self.item(s, o) if o.kind not in ("map",) else s.any(show(e)))]

    def index(self, s, e, o, j):
        """Obligation: the index is in range, or the key is there. A value of unknown type is never taken for a list
        in silence: the goal then carries that as an assumption."""
        site, n = self.site("index", e), s.number(j)
        has = s.keys.get((o.obj, j.key())) if o.obj and j.key() else None
        if o.kind == "map" or has is not None:
            name = ("prop", f"key {j.key()} of {o.obj}")
            if has is None:
                if boundary.asked_key(self, s, site, o, j):      # a key of a parameter's map: asked of the callers
                    return
                site.stuck.append("a map may lack the key")
                if j.key():
                    s.keys[o.obj, j.key()] = o.tags
                return
            guess = {Tag("guess", f"{o.name}: a map", o.obj, ("map",))} if o.kind == "any" else set()
            site.goals.append(Goal((name,), ((name, has, None),), frozenset(has | o.tags | guess), s.typed))
        elif o.kind not in SIZED and o.kind != "any":
            site.stuck.append("no sequence or map of the language itself")
        elif o.kind == "any" and j.kind not in ("int", "bool", "any") and boundary.asked_key(self, s, site, o, j):
            pass
        elif o.kind == "any" and j.kind not in ("int", "bool", "any"):
            site.stuck.append(f"an item by a {j.kind}: the container's type is not known, and a map may lack the key")
        elif n is None:
            site.stuck.append("the index is no number")
        else:
            size = s.length(o)
            low = -n if self.lang.index == "from_start" else -size - n         # 0 <= n, or -len <= n
            self.goal(s, "index", e, [("le", low), ("le", n - size + 1)], o.tags | j.tags)

    def cut(self, s, ps, vs):
        """o[lo:hi:step]: never an error, and the result is no longer than o."""
        o, rest = vs[0], iter(vs[1:])
        lo, hi, st = (next(rest) if p else None for p in ps)
        self.operator(s, *vs)
        if o.kind not in SIZED or o.kind == "range":
            if o.kind != "any":
                return [(s, s.any("a slice"))]
        size, tags = s.length(o), o.tags
        num = lambda v: None if v is None else s.number(v) if v.kind == "int" else None
        n, out = None, None
        if st is None and (lo is None or num(lo) is not None) and (hi is None or num(hi) is not None):
            tags = tags.union(*(v.tags for v in (lo, hi) if v))
            a, b = num(lo) if lo else Lin(0), num(hi) if hi else None
            if hi is None and not a.parts:                        # o[k:], o[-k:]
                out = self.split(s, size - abs(a.const), tags)
                out = [(q, (size - a if a.const >= 0 else Lin(-a.const)) if ok else (Lin(0) if a.const >= 0 else size)) for q, ok in out]
            elif lo is None and not b.parts:                      # o[:k], o[:-k]
                out = self.split(s, size - abs(b.const), tags)
                out = [(q, (b if b.const >= 0 else size + b) if ok else (size if b.const >= 0 else Lin(0))) for q, ok in out]
            elif lo is None and hi is None:
                out = [(s, size)]
        if out is None:
            t = s.fresh("n", self.tags(size) | tags, f"the length of a slice of {o.name}")
            s.add("le", t - size, tags)
            out = [(s, t)]
        res = []
        for q, t in out:
            if o.kind == "any":
                v = q.any(f"a slice of {o.name}", tags=self.tags(size))
                v.num = None
                q.lens[v.obj], q.kind[v.obj] = t, "any"
            else:
                v = q.new(o.kind, t, o.tags, f"a slice of {o.name}")
            res.append((q, v))
        return res

    # ---- conditions: every way to come out true or false
    def cond(self, s, e):
        self.step()
        out = self.cond1(s, e)
        if len(out) <= CAP:
            return out
        return [(self.meet(g), ok) for ok in (True, False) if (g := [a for a, b in out if b == ok])]

    def cond1(self, s, e):
        match e:
            case T.Un(op="not", e=x):
                return [(a, not ok) for a, ok in self.cond(s, x)]
            case T.Logic(op=op, items=items):
                todo, out = [s], []
                for x in items:
                    nxt = []
                    for a in todo:
                        for b, ok in self.cond(a, x):
                            if ok == (op == "or_value"):
                                out.append((b, ok))
                            else:
                                nxt.append(b)
                    todo = self.few(nxt)
                return out + [(a, op != "or_value") for a in todo]
            case T.Cmp(first=x, ops=ops, rest=ys):
                todo, out = self.ev(s, x), []
                for op, y in zip(ops, ys):
                    nxt = []
                    for a, v in todo:
                        for b, w in self.ev(a, y):
                            for c, ok in self.compare(b, op, v, w, x, y):
                                (nxt if ok else out).append((c, w) if ok else (c, False))
                    todo, x = nxt, y
                return out + [(a, True) for a, _ in todo]
            case T.IsKind(e=x, kinds=kinds):
                out = []
                for a, v in self.ev(s, x):
                    self.operator(a, v)
                    b = a.copy()
                    tag = Tag("test", f"{v.name}: {' or '.join(kinds)}, as tested, and no subclass with other rules", v.obj or 0, tuple(kinds))
                    if v.kind == "any" and isinstance(x, T.Name) and x.id in a.env:
                        self.narrow(a, x.id, v, kinds, tag)
                    out += [(a, True), (b, False)]
                return out
            case T.Prim(op="truth", args=(x,)):
                if isinstance(x, (T.Cmp, T.Logic, T.IsKind)) or isinstance(x, T.Un) and x.op == "not":
                    return self.cond(s, x)
                v = s.env.get(x.id) if isinstance(x, T.Name) and x.where == "local" and x.id not in self.shared else None
                if v is not None and v.kind == "any" and v.ty is not None and v.ty[0].opt and "narrow" not in OFF:
                    no = s.copy()                  # none, or not none and false; if it is true, it is not none
                    w = s.env[x.id] = self.declared(s, v.ty[0].sure(), v.ty[1] | v.tags, v.name)
                    return [(q, True) for q, ok in self.truth(s, w) if ok] + [(no, False)]
                return [y for a, v in self.ev(s, x) for y in self.truth(a, v)]
            case T.Const(v=bool(c)):
                return [(s, c)]
        return [y for a, v in self.ev(s, e) for y in self.truth(a, v)]

    def narrow(self, s, name, v, kinds, tag):
        """A test has told what v is."""
        ks, tags = set(kinds), v.tags | {tag}
        if ks <= {"int", "bool"}:
            num = s.fresh("z", tags, v.name)
            if v.num is not None:
                s.add("eq", num - v.num, tags, "link")
                s.typed.update({a: frozenset(tags) for a, _ in v.num.parts if a in self.info and {t.of for t in self.info[a][0]} == {v.obj}})
            s.env[name] = V("int", tags, num, v.obj, name=v.name)
        elif len(ks) == 1 and next(iter(ks)) in ("text", "bytes", "tuple", "list", "map", "set", "float"):
            kind = next(iter(ks))
            if kind != "float":
                n = s.length(v)
                s.lens[v.obj] = s.linked(n, tags)
                s.typed.update({a: frozenset(tags) for a, _ in n.parts if a in self.info and {t.of for t in self.info[a][0]} == {v.obj}})
                s.kind[v.obj] = kind
            s.env[name] = v.but(kind=kind, tags=tags, num=None)

    def truth(self, s, v):
        """Is v true: nonzero, nonempty, not none?"""
        if v.kind == "bool" and isinstance(v.const, bool):
            return [(s, v.const)]
        if v.kind == "none":
            return [(s, False)]
        self.operator(s, v)
        yes, no = s, s.copy()
        ts = []
        if (n := s.number(v)) is not None and v.kind != "bool":
            ts.append(n)
        if v.kind in SIZED or v.kind == "any":
            ts.append(yes.length(v))
            no.lens, no.kind, no.hyps = dict(yes.lens), dict(yes.kind), yes.hyps
        ways = {True, False}
        for t in ts:
            if not t.parts:
                ways = {t.const != 0}
            yes.add("ne", t, v.tags)
            no.add("eq", t, v.tags)
        return [(q, ok) for q, ok in ((yes, True), (no, False)) if ok in ways]

    def compare(self, s, op, a, b, x, y):
        if op in ("in", "notin"):
            out = self.member(s, a, b)
            return out if op == "in" else [(q, not ok) for q, ok in out]
        if op in ("same", "notsame") and "ref" in (a.kind, b.kind) and {a.kind, b.kind} <= {"ref", "none"}:
            p, q = (v.num if v.kind == "ref" else Lin(0) for v in (a, b))      # one record: one address; nil: 0
            d, tags = p - q, a.tags | b.tags
            if not d.parts:
                return [(s, (d.const == 0) == (op == "same"))]
            t, f = s, s.copy()
            t.add("eq", d, tags)
            f.add("ne", d, tags)
            return [(t, op == "same"), (f, op != "same")]
        if op in ("same", "notsame"):
            if "none" in (a.kind, b.kind):
                if a.kind == b.kind:
                    return [(s, op == "same")]
                v, n = (a, x) if b.kind == "none" else (b, y)
                if v.kind != "any":
                    return [(s, op != "same")]
                yes, no = s, s.copy()
                if isinstance(n, T.Name) and n.id in yes.env:
                    yes.env[n.id] = V("none", name=v.name)
                    if v.ty is not None and v.ty[0].opt and yes.env is not no.env and n.id not in self.shared and "narrow" not in OFF:
                        no.env[n.id] = self.declared(no, v.ty[0].sure(), v.ty[1] | v.tags, v.name)      # declared X or none, and not none
                return [(yes, op == "same"), (no, op != "same")]
            return [(s, True), (s.copy(), False)]
        self.operator(s, a, b)
        p, q = s.number(a), s.number(b)
        if p is not None and q is not None:
            d, tags = p - q, a.tags | b.tags
            yes = {"lt": ("le", d + 1), "le": ("le", d), "gt": ("le", -d + 1), "ge": ("le", -d), "eq": ("eq", d), "ne": ("ne", d)}[op]
            no = {"lt": ("le", -d), "le": ("le", -d + 1), "gt": ("le", d), "ge": ("le", d + 1), "eq": ("ne", d), "ne": ("eq", d)}[op]
            if not d.parts:
                return [(s, {"le": yes[1].const <= 0, "eq": yes[1].const == 0, "ne": yes[1].const != 0}[yes[0]])]
            t, f = s, s.copy()
            t.add(*yes, tags)
            f.add(*no, tags)
            return [(t, True), (f, False)]
        t, f = s, s.copy()
        for v, w in ((a, b), (b, a)):                             # equal to a literal text: as long as it
            if op in ("eq", "ne") and w.kind in ("text", "bytes") and w.const is not None and v.kind in ("any", w.kind):
                guess = set() if v.kind != "any" else {Tag("guess", f"{v.name}: a {w.kind}", v.obj, (w.kind,))}
                n = s.length(v)
                f.lens, f.kind = dict(s.lens), dict(s.kind)
                same, other = (t, f) if op == "eq" else (f, t)
                same.add("eq", n - len(w.const), v.tags | guess)
                if not w.const:
                    other.add("ne", n, v.tags | guess)
                break
        return [(t, True), (f, False)]

    def member(self, s, a, b):
        self.operator(s, a, b)
        yes, no = s, s.copy()
        n = s.number(a)
        if b.kind == "range" and n is not None and not b.data[2].parts and b.data[2].const > 0:
            yes.add("le", b.data[0] - n, a.tags | b.tags)
            yes.add("le", n - b.data[1] + 1, a.tags | b.tags)
        elif b.kind == "tuple" and b.items and n is not None and all(x.kind == "int" and x.num is not None and not x.num.parts for x in b.items):
            yes.add("le", Lin(min(x.num.const for x in b.items)) - n, a.tags)
            yes.add("le", n - max(x.num.const for x in b.items), a.tags)
        elif b.kind in ("map", "any") and b.obj and a.key():
            yes.keys[b.obj, a.key()] = b.tags
        return [(yes, True), (no, False)]

    # ---- bodies that run elsewhere
    def later(self, e):
        """A nested function's body. Nothing is known when it runs: not its arguments, and not the names around it."""
        keep, self.later_depth, shared, self.shared = self.depth, 1, self.shared, frozenset()
        s = State(self)
        for name, kind, how in e.params:
            s.env[name] = s.new("tuple" if how == "star" else "map", name=name) if how != "plain" else \
                s.new(kind, tags={Tag("declared", f"{name}: {kind}, as declared")}, name=name) if kind else s.any(name)
            s.escape(s.env[name])
        self.block([s], e.body)
        self.depth, self.later_depth, self.shared = keep, 0, shared

    def comp(self, s, e):
        """A comprehension, as the loops that it stands for. Its variables are its own."""
        if id(e) not in self.cache:
            body = (T.Do(T.Make("tuple", e.items, at=e.at), at=e.at),)
            for target, seq, conds in reversed(e.gens):
                for c in reversed(conds):
                    body = (T.If(c, body, (), at=e.at),)
                body = (T.For(target, seq, body, (), at=e.at),)
            self.cache[id(e)] = body, bound([T.For(t, T.Const(None), (), ()) for t, _, _ in e.gens])
        body, own = self.cache[id(e)]
        keep = {n: s.env.get(n) for n in own}
        one, size = len(e.gens) == 1 and not e.gens[0][2] and e.kind in ("list", "now"), None
        if one and isinstance(e.gens[0][1], (T.Name, T.Attr)):    # as many items as the sequence has now
            v = self.ev(s, e.gens[0][1])[0][1]
            if v.kind in SIZED and v.kind != "range":
                size = s.length(v), v.tags
        out = []
        for a in self.block([s], body).go:
            for n, v in keep.items():
                if v is None:
                    a.env.pop(n, None)
                else:
                    a.env[n] = v
            out.append((a, a.any("an iterator") if e.kind == "now" else a.new(e.kind, size[0] if size else None, size[1] if size else (), "a comprehension")))
        return out


WEIGHT = {"declared": 4, "stub": 4, "test": 2, "name": 3, "self": 3, "closed": 5, "guess": 20, "method": 12, "operators": 60, "fixed": 300, "alias": 100}


def weight(h):
    return (sum(WEIGHT.get(t.cls, 5) for t in h[1]), h[2] == "after", isinstance(h[2], tuple), repr(h[0]))


def check(f, language, context=None, extra=None, face=False):
    """The obligations of a function, as a Run. A function too large is run again with less care for its loops.
    context: the interfaces of the units that it calls (project.Context), or None: every call is unknown.
    extra: {"templates": try the loop templates too, "formulas": {a loop's line: [(origin, text)]} candidates from outside}.
    face: the run is for an interface only: no loop facts (an interface reads none), and a smaller budget."""
    outer = Meter.left                             # a check inside a check (a callee's interface) has a budget of its own,
    for simple in ((True,) if face else (False, True)):      # and gives the outer one back as it was
        run, Meter.left = Run(f, language, simple, context, extra, FACE_STEPS if face else STEPS), WORK
        try:
            return run.run()
        except (TooLarge, Work):
            pass
        finally:
            Meter.left = outer
    run.sites, run.too_large = {}, True
    return run


from . import project as boundary      # at the end: the border part of project.py is written in terms of this module
