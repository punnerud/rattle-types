"""rattle-types translate --to pytorch: the network must give the function's answer for every input within its ranges.

A fixed file and random functions, each tried on every input; then a weight is changed, as a training would, and verify() must say so.
Needs torch.
"""
import os
import random
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SRC), str(SRC / "cli")]
import torch                                                                   # noqa: E402

import tests_translate                                                         # noqa: E402
from anyport import cli, translate                                             # noqa: E402

FIXED = """# rattle: (a: -20 <= self <= 20, b: -20 <= self <= 20) -> -100 <= self <= 100
def pick(a, b):
    if a < b and a != 0:
        return abs(a) + 2 * b
    elif a == b or not b > 3:
        return max(a, -b)
    return min(a, b) - 1

# rattle: (a: -200 <= self <= 200, b: -20 <= self <= 20) -> int
def quotients(a, b):
    return a // 7 + a % 5 * 3 + b % 24

# rattle: (a: -30 <= self <= 30, b: 1 <= self <= 6) -> int
def loop(a, b):
    s = 0
    for i in range(5):
        if i < b and s < 1000:
            s += max(a, 0) + i
        elif s > -1000:
            s -= 1
    return s + pick(min(max(a, -20), 20), b)

# rattle: (a: 0 <= self <= 50, b: 0 <= self <= 50) -> int
def product(a, b):
    return a * b

# rattle: (a: int) -> int
def endless(a):
    return 0
"""


def check(text, expected_refused=()):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.py")
        Path(path).write_text(text)
        made, refused, done = translate.network(path, cli.Judge({}))
    assert {r[1] for r in refused} >= set(expected_refused), refused
    space = {}
    exec(made, space)
    truth = {}
    exec(text, truth)
    answers, neurons, bad = 0, 0, []
    for name in done:
        net, ranges = space[f"net_{name}"](), space[f"RANGES_{name}"]
        said, more = space["verify"](net, truth[name], ranges, limit=300_000)
        if said == "wrong":
            bad.append(f"{name}{tuple(more[0])}: the network says {more[1]}, the function {more[2]}")
        if said != "too large":
            answers += 1
            neurons += sum(x.out_features for x in net if isinstance(x, torch.nn.Linear))
    return done, refused, answers, neurons, bad, space, truth


def main():
    failed = []
    done, refused, tried, neurons, bad, space, truth = check(FIXED, ("product", "endless"))
    failed += bad
    if set(done) != {"pick", "quotients", "loop"}:
        failed.append(f"expected pick, quotients and loop, got {done}: {refused}")
    print(f"{'FAIL' if failed else 'ok  '} the fixed file: {len(done)} networks, right on every input; refused: " + ", ".join(r[1] for r in refused))
    # a changed weight, as after a training, is found
    net = space["net_pick"]()
    with torch.no_grad():
        net[-1].bias += 1
    said, more = space["verify"](net, truth["pick"], space["RANGES_pick"])
    if said != "wrong":
        failed.append(f"a changed network was {said}")
    print(f"{'ok  ' if said == 'wrong' else 'FAIL'} a changed weight: {said} {more}")

    # what the line promises, shown from the weights alone: never "proved" where trying every input says otherwise
    for name in ("pick",):
        net, ranges, promise = space[f"net_{name}"](), space[f"RANGES_{name}"], space[f"PROMISE_{name}"]
        said, more = space["prove"](net, ranges, promise)
        with torch.no_grad():
            net[-1].bias += 200
        after, example = space["prove"](net, ranges, promise)
        if said != "proved" or after != "wrong":
            failed.append(f"prove(): {said} {more}, and {after} {example} for a changed network")
        print(f"{'ok  ' if said == 'proved' and after == 'wrong' else 'FAIL'} prove(): {said} with {more} boxes; changed: {after} {example}")
    # what it would not check all of, it refuses
    refusals = 0
    for net, ranges in ((torch.nn.Sequential(torch.nn.Linear(2, 2, dtype=torch.float64)), [(0, 1), (0, 1)]), (space["net_pick"](), [(0, 1)])):
        try:
            space["prove"](net, ranges, (0, 1))
        except ValueError:
            refusals += 1
    if refusals != 2:
        failed.append("prove() answered for a network with two answers, or with a range missing")
    print(f"{'ok  ' if refusals == 2 else 'FAIL'} prove() refuses two answers, and a range too few")

    # the cache: the same question at once, a changed network anew, and never "proved" for a wrong one
    with tempfile.TemporaryDirectory() as d:
        net, ranges, promise = space["net_pick"](), space["RANGES_pick"], space["PROMISE_pick"]
        first = space["prove"](net, ranges, promise, cache=d)
        again = space["prove"](net, ranges, promise, cache=d)
        with torch.no_grad():
            net[-1].bias += 1
        near = space["prove"](net, ranges, promise, cache=d)
        with torch.no_grad():
            net[-1].bias += 200
        wrong = space["prove"](net, ranges, promise, cache=d)
        for name in os.listdir(d):                             # a cache that is nonsense may cost time, never an answer
            if "[" in Path(d, name).read_text():
                Path(d, name).write_text("[[[[0, 0], [0, 0]], 0]]")
        nonsense = space["prove"](net, ranges, promise, cache=d)
    good = first[0] == "proved" and again == ("proved", 0) and near[0] == "proved" and near[1] < first[1] and wrong[0] == nonsense[0] == "wrong"
    if not good:
        failed.append(f"cache: {first} {again} {near} {wrong} {nonsense}")
    print(f"{'ok  ' if good else 'FAIL'} cache: {first[1]} boxes, then {again[1]}, a slightly changed network {near[1]}, a wrong one is wrong")

    # and back: the program of a network answers as the network does, with no ranges at all
    nets = [space["net_pick"](), space["net_quotients"]()]
    for net in nets:
        back = {}
        exec(space["program"](net), back)
        inputs = [[rnd_.randint(-10 ** 6, 10 ** 6), rnd_.randint(-10 ** 6, 10 ** 6)] for rnd_ in [random.Random(5)] for _ in range(300)]
        inputs += [[a, b] for a in range(-20, 21, 3) for b in range(-20, 21, 3)]
        with torch.no_grad():
            want = net(torch.tensor(inputs, dtype=torch.float64))[:, 0].tolist()
        wrong = [(x, w, back["net"](*x)) for x, w in zip(inputs, want) if back["net"](*x) != w]
        if wrong:
            failed.append(f"program(): {wrong[:2]}")
    print(f"{'FAIL' if any(f.startswith('program') for f in failed) else 'ok  '} program(): the program of a network gives its answers, also far outside the ranges")
    changed = 0
    for seed in range(60):                                     # small nets with whole weights that no program made
        torch.manual_seed(seed)
        sizes = [(8, [(r, c, int(torch.randint(-3, 4, ()))) for r in range(8) for c in range(2)], [int(x) for x in torch.randint(-9, 10, (8,))]),
                 (1, [(0, c, int(torch.randint(-3, 4, ()))) for c in range(8)], [int(torch.randint(-9, 10, ()))])]
        net, ranges = space["build"](2, sizes), [(-6, 6), (-6, 6)]
        with torch.no_grad():
            every = net(torch.tensor([[a, b] for a in range(-6, 7) for b in range(-6, 7)], dtype=torch.float64))
        promise = (int(every.min()) + seed % 3 - 1, int(every.max()) - seed % 2)
        truth_ = "proved" if every.min() >= promise[0] and every.max() <= promise[1] else "wrong"
        said = space["prove"](net, ranges, promise)[0]
        changed += said == truth_
        if said != truth_:
            failed.append(f"prove() of net {seed}: {said}, and every input says {truth_}")
    print(f"{'ok  ' if changed == 60 else 'FAIL'} prove() agrees with trying every input on {changed} of 60 networks")

    rnd = random.Random(int(os.environ.get("SEED", "1")))
    many = int(os.environ.get("MANY", "40"))
    tests_translate.RANGES = [(0, 12), (1, 9), (-8, 8), (-9, -1)]
    made = [tests_translate.function(rnd, i, "python")[0] for i in range(many)]
    done, refused, tried, neurons, bad, *_ = check("\n".join(made))
    failed += bad[:5]
    if not tried:
        failed.append("no random function was made into a network")
    print(f"{'FAIL' if bad or not tried else 'ok  '} random functions: {len(done)} of {many} made into networks ({neurons} neurons), {tried} tried on every input")
    # the example on the page does what the page says
    done, refused, tried, _, bad, space, truth = check((SRC.parent / "lang" / "neural" / "examples" / "fare.py").read_text())
    said = space["prove"](space["net_fare"](), space["RANGES_fare"], space["PROMISE_fare"])[0] if done == ["fare"] else None
    if bad or said != "proved":
        failed.append(f"the example: {done} {refused} {bad} {said}")
    print(f"{'ok  ' if not bad and said == 'proved' else 'FAIL'} lang/neural/examples/fare.py: right on every input, and {said} from the weights")
    for f in failed[:8]:
        print("FAIL", f[:600])
    print(f"{len(failed)} failure(s)")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
