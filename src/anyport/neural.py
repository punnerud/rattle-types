"""rattle-types translate FILE --to pytorch: a proved function as a network of Linear and ReLU layers that computes it exactly.

Nothing is trained: the weights are worked out from the program. A value is a whole number with known bounds, written as a sum of
wires times whole numbers; `+`, `-` and `*` by a constant change only the sum, and everything else is made of ReLU:

    max(a, b) = b + relu(a - b)          a > b  is  relu(a - b) - relu(a - b - 1),  which is 0 or 1
    a if c else b = lo + relu(a - lo - M*(1 - c)) + relu(b - lo - M*c)

so the answers are exact for every input within the ranges of the rattle line, and mean nothing outside them. Loops of a known length
are unrolled, calls are written out, and both sides of an `if` are computed.
"""
from .syntax import Refused

EXACT = 2 ** 52                                                # float64 holds every whole number up to 2**53
ROUNDS, NEURONS, QUOTIENTS = 256, 20000, 2000


class Cannot(Exception):
    def __init__(self, why):
        self.why = why


class V:
    """A whole number: {wire: weight} plus a constant, and the least and the greatest it can be."""

    def __init__(self, terms, const, lo, hi):
        self.terms, self.const, self.lo, self.hi = terms, const, lo, hi
        if max(abs(lo), abs(hi), abs(const), *(abs(w) for w in terms.values())) > EXACT:
            raise Cannot("a number that a float of 64 bits does not hold exactly")

    @property
    def fixed(self):
        return self.lo if self.lo == self.hi else None


def number(k):
    return V({}, k, k, k)


def add(a, b, sign=1):
    terms = dict(a.terms)
    for w, k in b.terms.items():
        terms[w] = terms.get(w, 0) + sign * k
    ends = (b.lo, b.hi) if sign > 0 else (-b.hi, -b.lo)
    return V({w: k for w, k in terms.items() if k}, a.const + sign * b.const, a.lo + ends[0], a.hi + ends[1])


def sub(a, b):
    return add(a, b, -1)


def times(a, k):
    return V({w: x * k for w, x in a.terms.items() if k}, a.const * k, *sorted((a.lo * k, a.hi * k)))


class Net:
    """The wires: first the inputs, then one per neuron."""

    def __init__(self, ranges):
        self.inputs = [V({i: 1}, 0, lo, hi) for i, (lo, hi) in enumerate(ranges)]
        self.neurons, self.depth, self.seen = [], [0] * len(ranges), {}

    def relu(self, a):
        if a.hi <= 0:
            return number(0)
        if a.lo >= 0:
            return a
        key = (tuple(sorted(a.terms.items())), a.const)
        if key not in self.seen:
            if len(self.neurons) >= NEURONS:
                raise Cannot(f"it takes more than {NEURONS} neurons")
            self.seen[key] = len(self.depth)
            self.neurons.append(a)
            self.depth.append(1 + max((self.depth[w] for w in a.terms), default=0))
        return V({self.seen[key]: 1}, 0, 0, a.hi)

    # ---- truths are 0 or 1
    def positive(self, d):
        """1 if the whole number d is above 0, else 0."""
        if d.lo > 0 or d.hi <= 0:
            return number(int(d.lo > 0))
        one = sub(self.relu(d), self.relu(sub(d, number(1))))
        return V(one.terms, one.const, 0, 1)

    def both(self, a, b):
        x = self.relu(sub(add(a, b), number(1)))
        return V(x.terms, x.const, 0, min(a.hi, b.hi))

    def either(self, a, b):
        x = sub(add(a, b), self.both(a, b))
        return V(x.terms, x.const, max(a.lo, b.lo), min(1, a.hi + b.hi))

    def select(self, c, a, b):
        if c.fixed is not None:
            return a if c.fixed else b
        if a.terms == b.terms and a.const == b.const:
            return a
        lo, hi = min(a.lo, b.lo), max(a.hi, b.hi)
        x = self.relu(sub(sub(a, number(lo)), times(sub(number(1), c), hi - lo)))
        y = self.relu(sub(sub(b, number(lo)), times(c, hi - lo)))
        out = add(add(x, y), number(lo))
        return V(out.terms, out.const, lo, hi)

    def quotient(self, a, k, rounding):
        """a divided by the constant k > 0."""
        if rounding == "trunc" and a.lo < 0:
            neg = self.quotient(times(a, -1), k, "trunc")
            if a.hi <= 0:
                return times(neg, -1)
            return self.select(self.positive(sub(number(0), a)), times(neg, -1), self.quotient(self.relu(a), k, "trunc"))
        lo, hi = a.lo // k, a.hi // k
        if hi - lo > QUOTIENTS:
            raise Cannot(f"a division with more than {QUOTIENTS} possible quotients")
        q = number(lo)
        for j in range(lo + 1, hi + 1):
            q = add(q, self.positive(sub(a, number(j * k - 1))))
        return V(q.terms, q.const, lo, hi)


class Run:
    """The statements of one function, carried out on wires. Both sides of an `if` run; `active` says which one counts."""

    def __init__(self, net, p, functions, body_of, name, args, calling=()):
        self.net, self.p, self.functions, self.body_of = net, p, functions, body_of
        if name in calling:
            raise Cannot("a function that calls itself")
        self.calling = (*calling, name)
        self.env, self.done, self.result = dict(args), number(0), number(0)

    def run(self, body, active=None):
        for s in body:
            here = self.net.both(active or number(1), sub(number(1), self.done))
            tag = s[0]
            if here.fixed == 0:
                continue
            if tag == "return" and s[1] is not None:
                v = self.value(s[1])
                self.result = self.net.select(here, v, self.result)
                self.done = self.net.either(self.done, here)
            elif tag in ("set", "aug") and s[1][0] == "var":
                v = self.value(s[2] if tag == "set" else ("bin", s[2], s[1], s[3], s[-1]))
                name = s[1][1]
                self.env[name] = self.net.select(here, v, self.env.get(name, number(0)))
            elif tag == "if":
                c = self.value(s[1])
                inside = active or number(1)
                self.run(s[2], self.net.both(inside, c))
                self.run(s[3], self.net.both(inside, sub(number(1), c)))
            elif tag == "range":
                _, who, low, high, inside_, body_, _ = s
                a, b = self.value(low), self.value(high)
                if a.fixed is None or b.fixed is None:
                    raise Cannot("a loop whose length is not known before it runs")
                if b.fixed - a.fixed > ROUNDS:
                    raise Cannot(f"a loop of more than {ROUNDS} rounds")
                for i in range(a.fixed, b.fixed + (1 if inside_ else 0)):
                    self.env[who] = number(i)
                    self.run(body_, active)
            else:
                raise Cannot(f"this statement: {tag}")

    def value(self, e):
        net, tag = self.net, e[0]
        if tag == "int":
            return number(e[1])
        if tag == "bool":
            return number(int(e[1]))
        if tag == "var" and e[1] in self.env:
            return self.env[e[1]]
        if tag == "bin":
            return self.binary(e[1], self.value(e[2]), self.value(e[3]))
        if tag == "and":
            return net.both(self.value(e[1]), self.value(e[2]))
        if tag == "or":
            return net.either(self.value(e[1]), self.value(e[2]))
        if tag == "un":
            a = self.value(e[2])
            return sub(number(1), a) if e[1] == "!" else times(a, -1) if e[1] == "-" else a
        if tag == "if":
            return net.select(self.value(e[1]), self.value(e[2]), self.value(e[3]))
        if tag == "call":
            return self.call(e[1], [self.value(x) for x in e[2]])
        raise Cannot(f"this: {tag}")

    def binary(self, op, a, b):
        net = self.net
        if op == "+":
            return add(a, b)
        if op == "-":
            return sub(a, b)
        if op == "*":
            if a.fixed is None and b.fixed is None:
                raise Cannot("two values that are multiplied: ReLU layers do that only as a table")
            return times(b, a.fixed) if a.fixed is not None else times(a, b.fixed)
        if op == ">":
            return net.positive(sub(a, b))
        if op == "<":
            return net.positive(sub(b, a))
        if op == ">=":
            return net.positive(add(sub(a, b), number(1)))
        if op == "<=":
            return net.positive(add(sub(b, a), number(1)))
        if op in ("==", "!="):
            differs = add(net.positive(sub(a, b)), net.positive(sub(b, a)))
            differs = V(differs.terms, differs.const, 0, 1)
            return differs if op == "!=" else sub(number(1), differs)
        how = self.p.division.get(op)
        if how and how != "float":
            return self.divide("floor" if how in ("floor", "floormod") else "trunc", how.endswith("mod"), a, b)
        raise Cannot(f"the operator {op}")

    def divide(self, rounding, rest, a, b):
        if b.fixed is None or b.fixed <= 0:
            raise Cannot("a division by something that is not a constant above 0")
        q = self.net.quotient(a, b.fixed, rounding)
        return sub(a, times(q, b.fixed)) if rest else q

    def call(self, name, args):
        how = self.p.known.get(name)
        net = self.net
        if how in ("min", "max") and len(args) == 2:
            a, b = args
            if how == "max":
                out = add(b, net.relu(sub(a, b)))
                return V(out.terms, out.const, max(a.lo, b.lo), max(a.hi, b.hi))
            out = sub(a, net.relu(sub(a, b)))
            return V(out.terms, out.const, min(a.lo, b.lo), min(a.hi, b.hi))
        if how == "abs" and len(args) == 1:
            a = args[0]
            out = add(a, times(net.relu(times(a, -1)), 2))
            return V(out.terms, out.const, max(0, a.lo, -a.hi), max(abs(a.lo), abs(a.hi)))
        if how in ("divtrunc", "divfloor", "truncmod", "floormod") and len(args) == 2:
            return self.divide("floor" if how in ("divfloor", "floormod") else "trunc", how.endswith("mod"), *args)
        got = self.functions.get(self.p.fold(name.split(".")[-1].split("::")[-1]))
        if how is None and got is not None and got.sig and len(args) == len(got.sig.params):
            inner = Run(net, self.p, self.functions, self.body_of, got.name, zip((q for q, _ in got.sig.params), args), self.calling)
            inner.run(self.body_of(got))
            return inner.result
        raise Cannot(f"{name}()")


# ---------------------------------------------------------------- the layers

def ranges_of(sig):
    out = []
    for name, t in sig.params:
        if t[0] == "bool":
            out.append((0, 1))
            continue
        lo = [c + (op == "gt") for op, c in t[2] if op in ("gt", "ge", "eq") and type(c) is int] if t[0] == "must" else []
        hi = [c - (op == "lt") for op, c in t[2] if op in ("lt", "le", "eq") and type(c) is int] if t[0] == "must" else []
        if not lo or not hi:
            raise Cannot(f"its line gives {name} no range with two ends, and a network is exact only within one" if t[0] in ("int", "must") else f"{name} is no whole number")
        out.append((max(lo), min(hi)))
    return out


def layers(net, out):
    """[(number of outputs, [(row, column, weight)], [bias])]: Linear layers with ReLU between them, none after the last."""
    last = max((net.depth[w] for w in out.terms), default=0)
    first = len(net.inputs)
    needed = {}                                                # wire: the deepest layer that reads it
    live, todo = set(out.terms), list(out.terms)
    while todo:
        w = todo.pop()
        if w >= first:
            for x in net.neurons[w - first].terms:
                if x not in live:
                    live.add(x)
                    todo.append(x)
    for w in live:
        if w >= first:
            for x in net.neurons[w - first].terms:
                needed[x] = max(needed.get(x, 0), net.depth[w])
    for w in out.terms:
        needed[w] = last + 1
    # a wire that is read further up is carried there; relu does not change it once its least value is taken off
    low = {i: net.inputs[i].lo for i in range(first)}
    where = {i: (i, 0) for i in range(first)}                  # wire: (column, what to add to what is in it)
    made = []
    for depth in range(1, last + 1):
        here = [w for w in sorted(live) if w >= first and net.depth[w] == depth]
        carried = [w for w in where if needed.get(w, 0) > depth]
        weights, bias, now = [], [], {}
        for row, w in enumerate(here):
            v = net.neurons[w - first]
            weights += [(row, where[x][0], k) for x, k in v.terms.items()]
            bias.append(v.const + sum(k * where[x][1] for x, k in v.terms.items()))
            now[w] = (row, 0)
        for row, w in enumerate(carried, len(here)):
            col, plus = where[w]
            least = low.get(w, 0)
            weights.append((row, col, 1))
            bias.append(plus - least)
            now[w] = (row, least)
        made.append((len(bias), weights, bias))
        where = now
    made.append((1, [(0, where[x][0], k) for x, k in out.terms.items()], [out.const + sum(k * where[x][1] for x, k in out.terms.items())]))
    return made


def compile_function(p, g, functions, body_of):
    """(ranges, layers) of one function."""
    ranges = ranges_of(g.sig)
    net = Net(ranges)
    run = Run(net, p, functions, body_of, g.name, zip((q for q, _ in g.sig.params), net.inputs))
    try:
        run.run(body_of(g))
    except Refused as e:
        raise Cannot(e.why) from None
    return ranges, promise_of(g.sig), layers(net, run.result)


HEAD = '''"""Written by `rattle-types translate --to pytorch` from {source}.

Each network computes its function exactly for every input within the ranges written at it, and means nothing outside them.
The guarantee is of these weights. After any training, ask again: prove() shows what the line promises of the answer for every input,
from the weights alone; verify() tries every input and compares with the function itself; program() writes a network back as
Python, one function per neuron, and needs no ranges. prove(..., cache="folder") keeps what it has proved.
"""
import hashlib
import itertools
import json
import os

import torch


def build(inputs, layers):
    made = []
    for size, weights, bias in layers:
        linear = torch.nn.Linear(inputs, size, dtype=torch.float64)
        with torch.no_grad():
            linear.weight.zero_()
            for row, column, weight in weights:
                linear.weight[row, column] = weight
            linear.bias.copy_(torch.tensor(bias, dtype=torch.float64))
        made += [linear, torch.nn.ReLU()]
        inputs = size
    return torch.nn.Sequential(*made[:-1])


def program(net, name="net"):
    """A network of Linear and ReLU layers with whole weights, as Python: one function per neuron, and one that puts them together.
    It gives the network's answers for every whole number, with no ranges: Python's numbers have no end. A weight that is no whole
    number is refused and not rounded, since the program would then be another one than the network."""
    def whole(x):
        if x != int(x):
            raise ValueError(f"the weight {x} is no whole number: such a network has no exact program")
        return int(x)

    def total(weights, bias, names):
        parts = [(w, x) for w, x in zip((whole(w) for w in weights.tolist()), names) if w]
        out = " + ".join(x if w == 1 else f"{w} * {x}" for w, x in parts)
        b = whole(bias)
        return (f"{out} + {b}" if b else out) if out else str(b)

    linears = [layer for layer in net if isinstance(layer, torch.nn.Linear)]
    if [type(x) for x in net] != [torch.nn.Linear, torch.nn.ReLU] * (len(linears) - 1) + [torch.nn.Linear]:
        raise TypeError("only Linear and ReLU layers, one after the other, are understood")
    names = [f"x{i}" for i in range(linears[0].in_features)]
    functions, steps = [], []
    for k, layer in enumerate(linears):
        last = k == len(linears) - 1
        made = []
        for n in range(layer.out_features):
            weights = layer.weight[n]
            used = [x for w, x in zip(weights.tolist(), names) if w]
            body = total(weights[weights != 0], layer.bias[n].item(), used)
            who = f"{name}_{k}_{n}"
            body = body if last else f"max({body}, 0)"
            functions.append(f"def {who}({', '.join(used)}):\\n    return {body}")
            made.append(f"v{k}_{n}")
            steps.append(f"    v{k}_{n} = {who}({', '.join(used)})")
        names = made
    inputs = ", ".join(f"x{i}" for i in range(linears[0].in_features))
    answers = ", ".join(names)
    return "\\n\\n\\n".join(functions) + f"\\n\\n\\ndef {name}({inputs}):\\n" + "\\n".join(steps) + f"\\n    return {answers}\\n"


def bounds(net, low, high):
    """Least and greatest output for every input between low and high (one row per box), from the weights alone.
    Each neuron is bounded by straight lines in the inputs (as CROWN does it), so that what two neurons share is not forgotten."""
    linears = []
    for layer in net:
        if isinstance(layer, torch.nn.Linear):
            linears.append(layer)
        elif not isinstance(layer, torch.nn.ReLU):
            raise TypeError(f"{type(layer).__name__}: only Linear and ReLU layers, one after the other, are understood")
    if [type(x) for x in net] != [torch.nn.Linear, torch.nn.ReLU] * (len(linears) - 1) + [torch.nn.Linear]:
        raise TypeError("only Linear and ReLU layers, one after the other, are understood")
    def side(k, known, upper):
        rows = len(low)
        weights = linears[k].weight.expand(rows, -1, -1)
        constant = linears[k].bias.expand(rows, -1)
        for j in range(k - 1, -1, -1):
            l, u = known[j]
            both = (l < 0) & (u > 0)
            slope = torch.where(both, u / (u - l).clamp(min=1e-12), (l >= 0).to(l.dtype))          # the line above relu
            under = torch.where(both, (u > -l).to(l.dtype), (l >= 0).to(l.dtype))                  # and a line below it
            shift = torch.where(both, -slope * l, torch.zeros_like(l))
            plus, minus = weights.clamp(min=0), weights.clamp(max=0)
            constant = constant + torch.einsum("bmn,bn->bm", plus if upper else minus, shift)
            weights = plus * (slope if upper else under)[:, None, :] + minus * (under if upper else slope)[:, None, :]
            constant = constant + weights @ linears[j].bias
            weights = weights @ linears[j].weight
        near, far = (high, low) if upper else (low, high)
        return constant + torch.einsum("bmn,bn->bm", weights.clamp(min=0), near) + torch.einsum("bmn,bn->bm", weights.clamp(max=0), far)

    known = []
    for k in range(len(linears)):
        known.append((side(k, known, False), side(k, known, True)))
    return known[-1]


def fingerprint(net, ranges, promise, weights=True):
    """A name for this question: the layers, their weights (or only their sizes), the ranges and the promise."""
    said = ["bounds-1", [list(r) for r in ranges], list(promise)]
    for layer in net:
        said.append(type(layer).__name__)
        if isinstance(layer, torch.nn.Linear):
            said.append([layer.weight.tolist(), layer.bias.tolist()] if weights else list(layer.weight.shape))
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


def kept(folder, name, value=None):
    """Read, or with a value write, one file of the cache."""
    path = os.path.join(folder, name + ".json")
    if value is None:
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None
    os.makedirs(folder, exist_ok=True)
    with open(path + ".new", "w") as f:
        json.dump(value, f)
    os.replace(path + ".new", path)


def prove(net, ranges, promise, limit=200_000, batch=None, cache=None):
    """Is the answer, the output rounded, within promise = (least, greatest) for every whole input within the ranges?
    ("proved", boxes looked at), ("wrong", (inputs, answer)) or ("not proved", boxes looked at). Whole boxes of inputs are bounded at
    once, and one that is not settled is cut in two; a box of one input is just run. "not proved" is not "right".
    cache: a folder, or True for the one that rattle-types uses. The same weights, ranges and promise are answered from it, so whoever can write there is believed. A network of the
    same shape with other weights starts from the way the ranges were cut last time, and computes every bound anew."""
    linear = [x for x in net if isinstance(x, torch.nn.Linear)]
    if linear[-1].out_features != 1 or linear[0].in_features != len(ranges):
        raise ValueError(f"prove() takes a network with one answer and a range for each of its {linear[0].in_features} inputs")
    least, greatest = promise[0] - 0.499999, promise[1] + 0.499999
    widest_layer = max(max(x.weight.shape) for x in net if isinstance(x, torch.nn.Linear))
    batch = batch or max(1, min(2048, 4_000_000 // widest_layer ** 2))
    if cache is True:                                            # where the answers about code are kept too
        root = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        cache = os.path.join(os.environ.get("RATTLE_TYPES_CACHE") or os.path.join(root, "rattle-types"), "networks")
    cuts, same, shape = {}, None, None                           # cuts: box -> the input it was cut along
    if cache:
        same, shape = fingerprint(net, ranges, promise), fingerprint(net, ranges, promise, weights=False)
        if kept(cache, same) == "proved":
            return "proved", 0
        for box, along in kept(cache, shape) or []:
            cuts[tuple(map(tuple, box))] = along
    start, todo, old = [], [tuple((int(l), int(h)) for l, h in ranges)], dict(cuts)
    while todo:                                                  # the parts of a box cover it, whatever the cache says
        box = todo.pop()
        along = old.get(box)
        if along in range(len(box)) and box[along][0] < box[along][1]:
            l, h = box[along]
            todo += [box[:along] + (part,) + box[along + 1:] for part in ((l, (l + h) // 2), ((l + h) // 2 + 1, h))]
        else:
            start.append(box)
    cuts = {box: along for box, along in cuts.items() if box not in start}
    boxes = torch.tensor(start, dtype=torch.float64)             # box, input, (low, high)
    seen = 0
    with torch.no_grad():
        while len(boxes):
            now, boxes = boxes[:batch], boxes[batch:]
            seen += len(now)
            if seen > limit:
                return "not proved", seen
            low, high = now[:, :, 0], now[:, :, 1]
            middle = ((low + high) / 2).floor()
            got = net(middle)[:, 0]
            bad = (got < least) | (got > greatest)
            if bad.any():
                i = int(bad.nonzero()[0])
                return "wrong", (tuple(int(x) for x in middle[i]), got[i].round().item())
            a, b = bounds(net, low, high)
            open_ = ((a[:, 0] < least) | (b[:, 0] > greatest)) & (high > low).any(1)
            if not open_.any():
                continue
            now, low, high = now[open_], low[open_], high[open_]
            width = high - low
            widest = (width / torch.tensor([max(1, h - l) for l, h in ranges], dtype=torch.float64)).argmax(1)
            rows = torch.arange(len(now))
            if cache:
                for box, along in zip(now.long().tolist(), widest.tolist()):
                    cuts[tuple(map(tuple, box))] = along
            cut = ((low[rows, widest] + high[rows, widest]) / 2).floor()
            left, right = now.clone(), now.clone()
            left[rows, widest, 1], right[rows, widest, 0] = cut, cut + 1
            boxes = torch.cat([left, right, boxes])
    if cache:
        kept(cache, same, "proved")
        kept(cache, shape, [[box, along] for box, along in cuts.items()])
    return "proved", seen


def verify(net, function, ranges, limit=2_000_000, batch=65536):
    """("proved", None), ("wrong", (inputs, the network's answer, the right one)) or ("too large", how many inputs there are).
    Every input within the ranges is tried. The answer of a network is its output rounded to a whole number."""
    count = 1
    for low, high in ranges:
        count *= high - low + 1
    if count > limit:
        return "too large", count
    every = itertools.product(*(range(low, high + 1) for low, high in ranges))
    while some := list(itertools.islice(every, batch)):
        with torch.no_grad():
            got = net(torch.tensor(some, dtype=torch.float64))[:, 0].round().tolist()
        for inputs, answer in zip(some, got):
            if answer != function(*inputs):
                return "wrong", (inputs, answer, function(*inputs))
    return "proved", None
'''


def promise_of(sig):
    """(least, greatest) that the line promises of the result, or None."""
    t = sig.result
    if t[0] == "bool":
        return 0, 1
    lo = [c + (op == "gt") for op, c in t[2] if op in ("gt", "ge", "eq") and type(c) is int] if t[0] == "must" else []
    hi = [c - (op == "lt") for op, c in t[2] if op in ("lt", "le", "eq") and type(c) is int] if t[0] == "must" else []
    return (max(lo), min(hi)) if lo and hi else None


# Neural networks are one "language" with several environments, as SQL is: the layers are the same for all of them, and an environment
# is how they are written out. PyTorch is the only one so far
def write(source, made, python):
    """made: [(name, ranges, promise, layers)]. python: the same functions in Python, to verify against."""
    out = [HEAD.replace("{source}", source), python]
    for name, ranges, promise, some in made:
        out.append(f"RANGES_{name} = {ranges!r}\nPROMISE_{name} = {promise!r}\n\n\ndef net_{name}():\n    return build({len(ranges)}, {some!r})")
    return "\n\n".join(out) + "\n"


ENVIRONMENTS = {"pytorch": write}
