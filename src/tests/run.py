"""All checks (no argument), or each planted fault against the same checks with smaller sizes (--faults).
--loose: the same for the checking path (types, forget, obligations) in place of the porting path.
Exit 0 only if all checks pass, or if every fault is caught."""
import faulthandler
import os
import random
import sys
import time
sys.dont_write_bytecode = True
sys.stdout.reconfigure(line_buffering=True)
faulthandler.dump_traceback_later(3600 if "--loose" in sys.argv else 240, exit=True)      # no run should take this long: say where it is stuck
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import checks
import faults
from shared import linear
from checks import CHECKS, LOOSE, SAMPLES, Failed
if "--loose" in sys.argv:
    import looser
    import ctests
    import loosefaults
    CHECKS, faults.FAULTS = LOOSE, loosefaults.FAULTS

bad, total, t0 = 0, 0, time.time()
plant = "--faults" in sys.argv
for name, (f, size) in ({} if plant else CHECKS).items():
    t = time.time()
    try:
        n = f(random.Random(f"pyport1 {name}"), size)
        total += n
        print(f"ok    {name:18} {n:6} cases  {time.time() - t:5.1f} s  {getattr(f, 'seen', '') or {'through AnTT': lambda: looser.end_to_end.seen, 'random programs, loose': lambda: looser.SEEN, 'random programs, project': lambda: looser.SEEN_B, 'random programs, declared': lambda: ctests.SEEN, 'proofs on demand': lambda: ctests.on_demand.seen}.get(name, str)()}")
    except Failed as x:
        bad += 1
        print(f"FAIL  {name}: {x}")
if not plant:
    print(f"{total} cases, {bad} checks failed, {time.time() - t0:.1f} s")

part, parts = map(int, next((a[7:] for a in sys.argv if a.startswith("--part=")), "0/1").split("/"))      # --part=0/2: half of them
MINE = faults.FAULTS[part::parts]
small = {"random programs, loose": 40, "random programs, project": 25, "random programs, declared": 40, "arithmetic": 600, "roundtrip": 2, "samples": 25, "random programs": 60, "recheck index": 2}
if plant:
    print("planted faults, and the checks that caught them")
    for what, change in [("nothing planted", [])] + MINE:      # first: a check that fails anyway catches nothing
        caught = []
        linear.CACHE.clear()
        with faults.patched(*change):
            for name, (f, size) in CHECKS.items():
                try:
                    f(random.Random(f"pyport1 {name}"), small.get(name, size))
                except Failed as x:
                    caught.append(name)
                except Exception as x:
                    caught.append(f"{name} ({type(x).__name__})")
        linear.CACHE.clear()
        if not change:
            print("ok    nothing is planted, and every check passes at these sizes" if not caught else f"FAIL  without a fault: {', '.join(caught)}")
            if caught:
                sys.exit(1)
            continue
        bad += not caught
        print(f"{'ok   ' if caught else 'MISS '} {what:45} {', '.join(caught)}")
    print(f"{len(MINE)} faults, {bad} missed, {time.time() - t0:.1f} s")
    sys.exit(bool(bad))

if "--loose" in sys.argv:
    sys.exit(bool(bad))
print("\nresidual against source, in bytes (UTF-8; the residual as compact JSON)")
print(f"{'sample':14}{'source':>8}{'residual':>10}{'of it text':>12}{'rest':>7}   text = comments, docstrings, error messages")
import json, re
from pyport import forward
size = lambda x: len(json.dumps(x, separators=(",", ":"), ensure_ascii=False).encode()) if not isinstance(x, (bytes, str)) else len(x if isinstance(x, bytes) else x.encode())
sums = [0, 0, 0]
for name, src in SAMPLES.items():
    res = forward(src)[1]
    text = sum(size(c) for g in res.get("gaps", {}).values() for c in re.findall(r"#[^\r\n]*", g))
    text += sum(size(t) for st in res.get("style", {}).values() for t in [st.get("doc", "")] + st.get("msg", []))
    row = (size(src), size(res), text)
    sums = [a + b for a, b in zip(sums, row)]
    print(f"{name:14}{row[0]:8}{row[1]:10}{row[2]:12}{row[1] - row[2]:7}")
print(f"{'all':14}{sums[0]:8}{sums[1]:10}{sums[2]:12}{sums[1] - sums[2]:7}")
sys.exit(bool(bad))
