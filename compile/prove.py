"""Obligations as Rattle contracts: emit a few functions in plain Rattle (every operator is a proof goal), give
them the `requires` clauses that compile/contracts.py reads from the shared checker, and ask rattle-prove.

    python3 -I compile/prove.py list
    python3 -I compile/prove.py run NAME...        # each: a crate in scratch/compile/prove/NAME, one rattle-prove run

Each experiment says what it expects (holds | refused). The result is rattle-prove's own: "the verdict holds", or
the step that refused and its message. Times are wall seconds of the whole driver, under taskpolicy -b, 2 threads,
with the library's proofs taken from a cache (a clone of /Volumes/StorSSD/tmp/m7-all/cache in scratch/compile).

A loop's invariant is NOT produced by the checker today (its loop facts have no text): where an experiment has an
`invariants` text, it was written by hand, and the experiment says so.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from compile import contracts as K                              # noqa: E402
from compile import emit as E                                   # noqa: E402
from compile import run as R                                    # noqa: E402

WORK = R.SCRATCH / "prove"
DRIVER = R.RATTLE_ROOT / "rattle/tools/prove/rattle-prove"
CACHE_FROM = Path("/Volumes/StorSSD/tmp/m7-all/cache")
CACHE = R.SCRATCH / "pcache"                                    # a clone: the driver writes to its cache
KEY_CACHE = R.RATTLE_ROOT / "scratch/rel2/pcache"
KEY_SOURCE = R.RATTLE_ROOT / "rattle"
TACTIC = "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"


def c_samples():
    from cport.cdump import Unit
    from cport.clower import functions
    from cport.rules import language
    p = ROOT / "compile" / "samples" / "proofs.c"
    out = R.SCRATCH / "samples"
    out.mkdir(parents=True, exist_ok=True)
    return {name: f for name, _, f, why in functions(Unit(p, out=out / "proofs.json")) if f is not None}, language()


def corpus(lang):
    d = R.load()
    return {E.short(k): f for k, f in d["trees"]["plain", 0, lang].items()}, R.language(d, lang)


def bound(names, n):
    return [f"((pos 0 -ℤ pos {n}) ≤ℤ {x}) × ({x} ≤ℤ pos {n})" for x in names]


def header(crate, kind):
    return f"from RattleGenerated.Prelude use ThisTarget\nmod {kind} ⦃this_target : ThisTarget⦄ where\n\n"


# name -> (source, functions, options). options: expect; moved / given: use the checker's preconditions and the
# tree's entry facts (default True); own: {function: [clauses]} written here, not by the checker; invariants: the
# text of proofs/Invariants.antt, by hand; main: the body of main (it must return 0 on this machine)
EXPERIMENTS = {
    "straight": ("c-samples", ["add3", "scale", "rem"], {
        "expect": "holds", "main": "if add3(1, 2) != 6 { return 1; }\n    if scale(5) != 36 { return 2; }\n    if rem(7, 3) != 1 { return 3; }\n    0",
        "what": "straight-line C: overflow and divisor obligations, with the helper's moved preconditions as requires"}),
    "straight-bare": ("c-samples", ["add3", "scale", "rem"], {
        "expect": "refused", "moved": False, "main": "0",
        "what": "the same without the moved preconditions: Rattle must refuse (the control). Measured: it refuses add3 only; see rem-bare"}),
    "one": ("c-samples", ["scale"], {
        "expect": "holds", "main": "if scale(5) != 36 { return 2; }\n    0",
        "what": "one function alone: the cost of a crate"}),
    "unknown": ("c-samples", ["count_steps"], {
        "expect": "refused", "main": "0",
        "what": "the helper calls k + 1 unknown (a counter in a loop): does Rattle refuse the same goal?"}),
    "width": ("python", ["f262"], {
        "expect": "holds", "main": "0", "own": "bound31",
        "what": "Python's unbounded integers as i64: with |argument| <= 2^31 required (ours, the checker has no such obligation) "
                "Rattle should prove that no operation leaves 64 bits. Measured: refused, the product of two unknowns is "
                "beyond the default tactic; width-linear is the same for linear arithmetic, and holds"}),
    "width-bare": ("python", ["f262"], {
        "expect": "refused", "main": "0",
        "what": "the same without the bound: Rattle must refuse (the arguments may be anything in 64 bits)"}),
    "loop": ("c-samples", ["rising"], {
        "expect": "holds", "main": "0", "invariants": "rising",
        "what": "a C loop over an array: the entry fact len(xs) >= n and the moved 1 <= n as requires; the index and "
                "i - 1 goals need a loop invariant, written by hand"}),
    "loop-bare": ("c-samples", ["rising"], {
        "expect": "refused", "main": "0",
        "what": "the same without an invariant: what Rattle asks for"}),
    "java-loop": ("java", ["f091"], {
        "expect": "holds", "main": "0", "invariants": "f091", "own": "len31",
        "what": "a Java loop with wrapping arithmetic and an index: the invariant by hand"}),
}

EXPERIMENTS["width-linear"] = ("python", ["f258", "f286"], {
    "expect": "holds", "main": "0", "own": "bound31",
    "what": "as width, for two functions whose arithmetic is linear (+, -, a constant factor)"})
EXPERIMENTS["java-scalars"] = ("java", [f"f{n}" for n in range(222, 252)], {
    "expect": "holds", "main": "0",
    "what": "30 Java functions of the scalar family at once (wrapping arithmetic, no index): no contract is needed, "
            "and the time against `one` is the cost of a function in a crate"})
EXPERIMENTS["rem-bare"] = ("c-samples", ["rem"], {
    "expect": "holds", "moved": False, "main": "if rem(7, 3) != 1 { return 3; }\n    0",
    "what": "rem alone WITHOUT the precondition that the helper moved (a > INT_MIN, for -a in the guard of b == -1): "
            "that branch cannot be reached after `if (b <= 0) return 0`, so Rattle should need no precondition"})
EXPERIMENTS["dialect"] = ("java", ["f000", "f091", "f309"], {
    "expect": "holds", "mode": "run", "deps": "core", "main": "let xs = [1i32, -2i32, 3i32];\n    if f000(&xs) != -2i32 { return 1; }\n    0",
    "what": "the run-mode text (Rust dialect, obligations checked at run time) with NO contract: does Rattle give a verdict "
            "(safe: no undefined behaviour, it may panic) for free?"})

# By hand. The names are Rattle's: the loop is `loop-` and the first variable that its test reads; `now` has the
# function's variables. `loop-bare` shows what Rattle asks for: only the lower bound of the hidden counter is missing
# (the upper bound comes from the loop's test and the `requires`), which is the checker's own loop fact 1 <= i.
INVARIANTS = {
    "rising": """from Rattle.{crate}.crate.given use rising-given
from RattleIntegers.Integer use pos, ◌≤ℤ◌

abbrev pub rising {{𝓁}} : rising-given {{𝓁, _}}
rising = record {{
  loop-it_1 = λ now. pos 1 ≤ℤ now.it_1;
}}
""",
    "f091": """from Rattle.{crate}.crate.given use f091-given
from RattleIntegers.Integer use pos, ◌≤ℤ◌

abbrev pub f091 {{𝓁}} : f091-given {{𝓁, _}}
f091 = record {{
  loop-it_1 = λ now. pos 0 ≤ℤ now.it_1;
}}
""",
}


def build(name, write=True):
    source, names, opt = EXPERIMENTS[name]
    trees, L = c_samples() if source == "c-samples" else corpus(source)
    t = E.target(L)
    functions = {n: trees[n] for n in names}
    requires, report = {}, []
    mode = opt.get("mode", "prove")
    for n, f in functions.items():
        if mode == "run":
            break
        em = E.Emit(f, L, functions, "prove")
        clauses, lines = K.requires(f, L, em.kinds, t.lo, t.hi, use_moved=opt.get("moved", True), use_given=opt.get("given", True))
        if opt.get("own") == "bound31":
            own = bound([p for p in em.params if em.kinds[p] == "int"], 1 << 31)
            clauses, lines = clauses + own, lines + [f"ours, not the checker's: requires {{ {c} }}" for c in own]
        if opt.get("own") == "len31":
            own = [f"pos (length {p}.now) ≤ℤ pos 2147483647" for p in em.params if em.kinds[p] == "list"]
            clauses, lines = clauses + own, lines + [f"ours, not the checker's (a JVM array's length is an int): requires {{ {c} }}" for c in own]
        requires[n] = clauses
        report += [f"{n}: {line}" for line in lines]
    crate = "p" + name.replace("-", "_")
    text, refused, emits = E.module(functions, L, mode, f"fn main() -> u8 {{\n    {opt['main']}\n}}\n", requires)
    if refused:
        raise SystemExit(f"{name}: the emitter refuses {refused}")
    folder = WORK / name
    if not write:
        return crate, folder, report, text
    if folder.exists():
        subprocess.run(["rm", "-rf", str(folder)], check=True)
    (folder / "crate" / "src").mkdir(parents=True)
    (folder / "crate" / "proofs").mkdir()
    (folder / "crate" / "src" / "main.rt").write_text(text)
    (folder / "crate" / "proofs" / "Lib.antt").write_text(TACTIC)
    if opt.get("invariants"):
        (folder / "crate" / "proofs" / "Invariants.antt").write_text(header(crate, "invariants") + INVARIANTS[opt["invariants"]].format(crate=crate))
    return crate, folder, report, text


def prove(name, threads=2):
    crate, folder, report, text = build(name)
    if not CACHE.exists():
        subprocess.run(["cp", "-Rc", str(CACHE_FROM), str(CACHE)], check=True)
    cmd = ["taskpolicy", "-b", str(DRIVER), "--threads", str(threads), "--target", "aarch64-macos", "--rattle", str(R.RATTLE),
           "--cache", str(CACHE), "--key-cache", str(KEY_CACHE), "--key-source", str(KEY_SOURCE),
           "--work", str(folder / "work"), "--output", str(folder / "out"), f"{crate}={folder / 'crate'},{EXPERIMENTS[name][2].get('deps', 'core')}"]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, env=R.env())
    took = time.time() - t0
    log = p.stdout + p.stderr
    (folder / "prove.log").write_text(log)
    holds = p.returncode == 0 and "the verdict holds" in log
    steps = [line.split(": ")[-1] for line in log.splitlines() if line.startswith(f"rattle-prove: {crate}: ") and len(line.split(": ")) == 3]
    res = {"experiment": name, "what": EXPERIMENTS[name][2]["what"], "functions": EXPERIMENTS[name][1], "expected": EXPERIMENTS[name][2]["expect"],
           "result": "holds" if holds else "refused", "seconds": round(took, 1), "last step": steps[-1] if steps else None,
           "contracts": report, "by hand": ["proofs/Invariants.antt"] if EXPERIMENTS[name][2].get("invariants") else []}
    if holds:
        run = subprocess.run([str(folder / "out")], capture_output=True, text=True)
        res["the proved program's exit status"] = run.returncode
        res["binary bytes"] = (folder / "out").stat().st_size
    else:
        res["message"] = "\n".join(l for l in log.splitlines() if not l.startswith("rattle-prove:"))[-2500:]
    (folder / "result.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    return res


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] == "list":
        for n, (src, fs, opt) in EXPERIMENTS.items():
            print(f"{n:15} {src:10} {','.join(fs):22} expect {opt['expect']:8} {opt['what']}")
        return 0
    if argv[0] == "show":
        for n in argv[1:]:
            crate, folder, report, text = build(n, write=False)
            print(text, "\n".join(report), sep="\n")
        return 0
    for n in argv[1:]:
        res = prove(n)
        print(json.dumps(res, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
