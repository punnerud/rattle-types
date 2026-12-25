"""A reference evaluator for the checking tree under Go's rules (goport/rules.py): what a lowered tree means for Go.
It is compared with real Go binaries (goport/harness.py). It is not the shared checker: that reads the same tree on
unknown values and finds obligations.

Every obligation is watched while it runs: each division, shift, index and slice expression and each pointer that is
followed records whether its condition held. A run ends with ("ok", value), ("err", kind) with kind one of divisor,
shift, index, slice, nil, nilmap, size, panic, ("open", why) where Go itself does not fix the answer, or ("stuck", why) where the tree has something
that this evaluator does not run.

Values: int, bool, bytes (a string), Slice (a slice or an array: a window on a shared buffer), Map, a tuple for
several results, Rec (a struct, or the box of a variable whose address is taken: an object with fields; a pointer is
the Rec itself, nil is None, and two pointers are the same if they are one Rec), and Err (an error that is not nil).

A struct is a value in Go, and the tree says so: every copy is a Record node that the lowering wrote. The evaluator
copies nothing by itself. `alias` notes, for the harness's count, the runs in which a record was written through one
name and then read through another.

Open, because Go does not fix the answer: the capacity of what append or []byte(s) allocates. Such a slice is
`loose`: cap(), a reslice beyond its length, a second append from it while the first result is alive, and a store
that the uncertain sharing could make visible elsewhere all end the run as "open".
"""
import json
import weakref

from shared import refine
from shared import tree as T
from .planted import ACTIVE
from .proposed import Reslice, Wrap
from .rules import Raised, floordiv, floormod, shl, shr, truncdiv, truncmod, wrap


class Stuck(Exception):
    pass


class Open(Stuck):
    """Go does not fix the answer here: the room that append or a conversion allocates."""


class Done(Exception):
    def __init__(self, value):
        self.value = value


class Brk(Exception):
    pass


class Cont(Exception):
    pass


class Buf:
    """The array behind slices. maybe: buffers that this one is the same array as, or not: Go does not say."""
    __slots__ = ("items", "maybe", "__weakref__")

    def __init__(self, items):
        self.items, self.maybe = items, []

    def shared(self):
        return any(r() is not None for r in self.maybe)


class Slice:
    """items off .. off+n-1 of a buffer, with room up to off+cap. loose: the real capacity is cap or more, unknown."""
    __slots__ = ("buf", "off", "n", "cap", "loose")

    def __init__(self, buf, off, n, cap, loose=False):
        self.buf, self.off, self.n, self.cap, self.loose = buf, off, n, cap, loose

    def __len__(self):
        return self.n

    def list(self):
        return self.buf.items[self.off:self.off + self.n]


def new_slice(items, loose=False):
    items = list(items)
    return Slice(Buf(items), 0, len(items), len(items), loose)


class Map(dict):
    nil = False


class Rec:
    """A record: a struct, or a box. f: {field name: value}, in the order of the fields."""
    __slots__ = ("type", "f", "wrote")

    def __init__(self, type, f):
        self.type, self.f, self.wrote = type, f, None      # wrote: the names through which it was last written


class Err:
    """An error value that is not nil. Nothing of it is ever read."""


def root(e):
    """The name through which a Field's record is reached, or None."""
    while isinstance(e, (T.Field, T.NonNil, T.Ref)):
        e = e.e
    return e.id if isinstance(e, T.Name) else None


def encode(v):
    """A value as JSON data, the way the harness's Go driver prints it."""
    if isinstance(v, Slice):
        return [encode(x) for x in v.list()]
    if isinstance(v, (bytes, tuple, list)):
        return [encode(x) for x in v]
    if isinstance(v, Map):                      # the pairs in the order of their JSON text, as the driver sorts them
        return None if v.nil else sorted(([encode(k), encode(x)] for k, x in v.items()), key=lambda p: json.dumps(p, separators=(",", ":")))
    return v


def same(a, b):
    return encode(a) == encode(b) if isinstance(a, Slice) else a == b


class Run:
    def __init__(self, f, funcs=None, fuel=None, depth=0, watch=None, alias=None):
        self.f, self.funcs, self.depth = f, funcs or {}, depth
        self.fuel = fuel if fuel is not None else [300_000]
        self.watch = [] if watch is None else watch         # (kind, at, held), of this function and of those it calls
        self.alias = [0, 0] if alias is None else alias     # reads of a record through another name than wrote it: of the
                                                            # same call, and of another call

    def call(self, args):
        env = {p[0]: a for p, a in zip(self.f.params, args)}
        try:
            self.block(self.f.body, env)
        except Done as d:
            return ("ok", d.value)
        except Raised as r:
            return ("err", r.kind)
        except Open as s:
            return ("open", str(s))
        except Stuck as s:
            return ("stuck", str(s))
        except RecursionError:
            return ("stuck", "too deep")
        return ("ok", None)

    def tick(self):
        self.fuel[0] -= 1
        if self.fuel[0] < 0:
            raise Stuck("no fuel")

    def obligation(self, kind, at, held, raised=None):
        self.watch.append((kind, at, held))
        if not held:
            raise Raised(raised or kind)

    # ---- statements
    def block(self, body, env):
        for s in body:
            self.stmt(s, env)

    def stmt(self, s, env):
        self.tick()
        match s:
            case T.Assign(targets=ts, e=e):
                v = self.ex(e, env)              # the right side first; the target's bounds are checked at the store
                for t in ts:
                    self.store(t, v, env)
            case T.Do(e=e):
                self.ex(e, env)
            case T.If(c=c, then=a, orelse=b):
                self.block(a if self.truth(self.ex(c, env)) else b, env)
            case T.While(c=c, body=b):
                while self.truth(self.ex(c, env)):
                    self.tick()
                    try:
                        self.block(b, env)
                    except Brk:
                        break
                    except Cont:
                        continue
            case T.For(target=t, seq=e, body=b):
                seq = self.ex(e, env)
                i = 0
                while True:
                    self.tick()
                    if isinstance(seq, tuple) and seq and seq[0] == "enumerate":
                        if i >= len(seq[1]):
                            break
                        v = (i, self.item(seq[1], i))
                    elif isinstance(seq, range):
                        if i >= len(seq):
                            break
                        v = seq[i]
                    elif isinstance(seq, (Slice, bytes)):
                        if i >= len(seq):       # a slice's items are read as the loop goes; its length is fixed
                            break
                        v = self.item(seq, i)
                    else:
                        raise Stuck("a loop over a value that is no slice, array or range")
                    i += 1
                    self.store(t, v, env)
                    try:
                        self.block(b, env)
                    except Brk:
                        break
                    except Cont:
                        continue
            case T.Return(e=e):
                raise Done(self.ex(e, env))
            case T.Break():
                raise Brk()
            case T.Continue():
                raise Cont()
            case T.Raise(reads=(T.Const(v=str() as kind),)):
                raise Raised(kind)
            case _:
                raise Stuck(f"statement {type(s).__name__}")

    def store(self, t, v, env):
        match t:
            case T.Name(id=n, where="local"):
                env[n] = v
            case T.Item(seq=s, i=i):
                seq = self.ex(s, env)
                j = self.ex(i, env)
                if isinstance(seq, Map):
                    if seq.nil and "nil map write ok" not in ACTIVE:
                        raise Raised("nilmap")
                    seq[j] = v
                    return
                if not isinstance(seq, Slice):
                    raise Stuck("a store into a value that is no slice, array or map")
                self.index(seq, j, t.at)
                self.write(seq.buf, seq.off + j, v)
            case T.Field(e=x, name=n):
                o = self.record(x, t, env)
                if n not in o.f:
                    raise Stuck(f"a store into the field {n} of a {o.type}")
                o.f[n] = v
                o.wrote = (self.depth, root(x))
            case T.Make(kind="tuple", items=ts):
                if not isinstance(v, tuple) or len(v) != len(ts):
                    raise Stuck("several targets for a value that is no tuple of as many")
                for x, y in zip(ts, v):
                    self.store(x, y, env)
            case _:
                raise Stuck(f"store into {type(t).__name__}")

    def record(self, x, node, env):
        """The record that the Field `node` reads or writes. nil: Go panics. The lowering states that as a NonNil
        around x; where it did not, the failure is noted at the Field itself, where no checker has a site."""
        o = self.ex(x, env)
        if o is None:
            self.obligation("nil", node.at, False)
        if not isinstance(o, Rec):
            raise Stuck("a field of a value that is no record")
        return o

    def write(self, buf, k, v):
        if buf.shared():
            raise Open("a store that another slice sees or not, by how far append grew")
        buf.items[k] = v

    def truth(self, v):
        if not isinstance(v, bool):
            raise Stuck("a condition that is no bool")
        return v

    def index(self, seq, i, at):
        n = len(seq)
        held = 0 <= i < n if "negative index" not in ACTIVE else -n <= i < n
        self.obligation("index", at, held)

    def item(self, seq, i):
        return seq.buf.items[seq.off + i] if isinstance(seq, Slice) else seq[i]

    # ---- expressions
    def ex(self, e, env):
        self.tick()
        match e:
            case T.Const(v=v):
                return v
            case T.Name(id=n, where="local"):
                if n not in env:
                    raise Stuck(f"{n} unassigned")
                return env[n]
            case Wrap(bits=b, signed=s, e=T.Op(op="shl", l=l, r=r) as inner):
                x, n = self.ex(l, env), self.ex(r, env)
                self.obligation("shift", inner.at, n >= 0)
                return shl(x, n, b, s)
            case refine.Meets(e=x) | refine.Known(e=x):                  # a condition of a type stops nothing: the value is x
                return self.ex(x, env)
            case Wrap(bits=b, signed=s, e=x):
                return wrap(self.ex(x, env), b, s)
            case T.Op(op=op, l=l, r=r):
                a = self.ex(l, env)
                b = self.ex(r, env)
                return self.op(op, a, b, e.at)
            case T.Un(op=op, e=x):
                v = self.ex(x, env)
                if op == "not":
                    return not self.truth(v)
                if isinstance(v, bool) or not isinstance(v, int):
                    raise Stuck(f"{op} of a value that is no integer")
                return -v if op == "neg" else ~v if op == "inv" else v
            case T.Cmp(first=a, ops=ops, rest=rest):
                x = self.ex(a, env)
                for op, r in zip(ops, rest):
                    y = self.ex(r, env)
                    if op in ("same", "notsame"):
                        if not all(v is None or isinstance(v, (Rec, Err)) for v in (x, y)):
                            raise Stuck("an identity test of values that are no pointers")
                        ok = (x is y) == (op == "same")
                    elif op == "in":
                        ok = x in y
                    elif op in ("eq", "ne"):
                        ok = same(x, y) == (op == "eq")
                    else:
                        if type(x) is not type(y) or not isinstance(x, (int, bytes)) or isinstance(x, bool):
                            raise Stuck("an ordering of values that are no two integers or two strings")
                        ok = {"lt": x < y, "le": x <= y, "gt": x > y, "ge": x >= y}[op]
                    if not ok:
                        return False
                    x = y
                return True
            case T.Logic(op=op, items=items):
                v = None
                for x in items:
                    v = self.truth(self.ex(x, env))
                    if (op == "and_value") != v:
                        return v
                return v
            case T.Item(seq=s, i=i):
                seq = self.ex(s, env)
                j = self.ex(i, env)
                if isinstance(seq, Map):         # only under a planted fault: Go's own m[k] is Method get
                    self.obligation("index", e.at, j in seq)
                    return seq[j]
                if not isinstance(seq, (Slice, bytes)):
                    raise Stuck("an index into a value that is no slice, array or string")
                self.index(seq, j, e.at)
                return self.item(seq, j)
            case Reslice():
                return self.reslice(e, env)
            case T.Record(type=name, fields=fields, items=items):
                return Rec(name, {n: self.ex(x, env) for (n, _), x in zip(fields, items, strict=True)})
            case T.Field(e=x, name=n):
                o = self.record(x, e, env)
                if n not in o.f:
                    raise Stuck(f"the field {n} of a {o.type}")
                if o.wrote is not None and o.wrote != (self.depth, root(x)):
                    self.alias[o.wrote[0] != self.depth] += 1
                return o.f[n]
            case T.Ref(e=x):
                o = self.ex(x, env)
                if not isinstance(o, Rec):
                    raise Stuck("the address of a value that is no record")
                return o
            case T.NonNil(e=x):
                o = self.ex(x, env)
                self.obligation("nil", e.at, o is not None)
                return o
            case T.Make(kind="list", items=items):
                return new_slice(self.ex(x, env) for x in items)
            case T.Make(kind="tuple", items=items):
                return tuple(self.ex(x, env) for x in items)
            case T.Make(kind="map", items=items):
                vs = [self.ex(x, env) for x in items]
                return Map(zip(vs[::2], vs[1::2]))
            case T.Apply(shown="nil map"):
                m = Map()
                m.nil = True
                return m
            case T.Method(e=x, name="get", args=(k, d)):
                m, key = self.ex(x, env), self.ex(k, env)
                zero = self.ex(d, env)
                return m.get(key, zero)
            case T.Method(e=x, name="delete", args=(k,)):
                m, key = self.ex(x, env), self.ex(k, env)
                m.pop(key, None)
                return None
            case T.Prim(op=op, args=args):
                return self.prim(e, op, args, env)
            case T.Call(fn=fn, reads=reads):
                f = self.funcs.get(fn)
                if f is None:
                    raise Stuck(f"a call of {fn}, which was not lowered")
                if self.depth > 40:
                    raise Stuck("too deep")
                got = Run(f, self.funcs, self.fuel, self.depth + 1, None, self.alias).call([self.ex(x, env) for x in reads])
                if got[0] == "ok":
                    return got[1]
                raise Raised(got[1]) if got[0] == "err" else Open(got[1]) if got[0] == "open" else Stuck(got[1])
        raise Stuck(f"expression {type(e).__name__} {getattr(e, 'op', '')}")

    def prim(self, e, op, args, env):
        if op == "append":
            s = self.ex(args[0], env)
            items = []
            for x in args[1:]:
                if isinstance(x, T.Star):
                    v = self.ex(x.e, env)
                    items += v.list() if isinstance(v, Slice) else list(v)
                else:
                    items.append(self.ex(x, env))
            return self.append(s, items)
        vs = [self.ex(x, env) for x in args]
        if op == "len":
            return len(vs[0])
        if op == "cap":
            if vs[0].loose:
                raise Open("the capacity of what append or a conversion made")
            return vs[0].cap
        if op == "range":
            return range(*vs)
        if op == "enumerate":
            return ("enumerate", vs[0])
        if op in ("min", "max"):
            return min(vs) if op == "min" else max(vs)
        if op == "truth":
            return self.truth(vs[0])
        if op == "copy" and e.data == "list":
            if isinstance(vs[0], bytes):         # []byte(s): Go does not say how much room it has
                return new_slice(vs[0], loose=True)
            return new_slice(vs[0].list())
        raise Stuck(f"primitive {op}")

    def append(self, s, items):
        if not isinstance(s, Slice):
            raise Stuck("append to a value that is no slice")
        if not items:
            return s
        end, k = s.off + s.n, len(items)
        if "append always copies" in ACTIVE:
            return new_slice(s.list() + items, loose=True)
        if s.loose:                              # in place or not: Go does not say. Either way the result reads the same
            if s.buf.shared():
                raise Open("a second append from a slice whose room is not fixed, while the first result is alive")
            out = new_slice(s.list() + items, loose=True)
            s.buf.maybe.append(weakref.ref(out.buf))
            out.buf.maybe.append(weakref.ref(s.buf))
            return out
        if s.n + k <= s.cap:                     # room enough: the items go into the shared array
            for j, v in enumerate(items):
                self.write(s.buf, end + j, v)
            return Slice(s.buf, s.off, s.n + k, s.cap)
        return new_slice(s.list() + items, loose=True)

    def reslice(self, e, env):
        seq = self.ex(e.seq, env)
        lo = self.ex(e.lo, env) if e.lo is not None else 0
        hi = self.ex(e.hi, env) if e.hi is not None else len(seq)
        top = self.ex(e.max, env) if e.max is not None else None
        if isinstance(seq, bytes):
            self.obligation("index", e.at, 0 <= lo <= hi <= len(seq), "slice")
            return seq[lo:hi]
        if not isinstance(seq, Slice):
            raise Stuck("a slice of a value that is no slice, array or string")
        if seq.loose and (hi > seq.n or top is not None and top > seq.n):
            if lo < 0 or hi < 0 or (top is not None and (top < hi or top < 0)) or lo > hi:
                self.obligation("index", e.at, False, "slice")
            raise Open("a reslice beyond the length of what append or a conversion made")
        room = seq.cap if "slice bound against len" not in ACTIVE else seq.n
        held = 0 <= lo <= hi <= (room if top is None else top) and (top is None or top <= room)
        self.obligation("index", e.at, held, "slice")
        if top is not None:
            return Slice(seq.buf, seq.off + lo, hi - lo, top - lo)
        return Slice(seq.buf, seq.off + lo, hi - lo, seq.cap - lo, seq.loose)

    def op(self, op, a, b, at):
        if op == "mul" and isinstance(a, Slice):     # the zero values of make and of an array
            if b > 1 << 22:
                raise Stuck("a make of more than 4 million items")
            return new_slice(a.list() * b)
        if op == "add" and isinstance(a, bytes) and isinstance(b, bytes):
            return a + b
        for v in (a, b):
            if isinstance(v, bool) or not isinstance(v, int):
                raise Stuck(f"{op} of a value that is no integer")
        if op in ("truncdiv", "truncmod", "floordiv", "floormod"):
            self.watch.append(("divisor", at, b != 0))
            return {"truncdiv": truncdiv, "truncmod": truncmod, "floordiv": floordiv, "floormod": floormod}[op](a, b)
        if op in ("shl", "ashr"):
            self.obligation("shift", at, b >= 0)
            if op == "shl":
                if b > 4096:
                    raise Stuck("a shift left by more than 4096 bits with no width around it")
                return a << b
            return shr(a, b)
        return {"add": lambda: a + b, "sub": lambda: a - b, "mul": lambda: a * b, "bitand": lambda: a & b,
                "bitor": lambda: a | b, "bitxor": lambda: a ^ b}[op]()
