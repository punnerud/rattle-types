"""Prove the merge kernel, check that faults in it are refused, and test the built program.

    python3 -I mergekernel/prove.py prove     # rattle-prove over the kernel and the program; writes the program
    python3 -I mergekernel/prove.py faults    # plant each fault in a copy and require rattle-prove to refuse it
    python3 -I mergekernel/prove.py build     # build with no proofs (rattle-mac), for a quick try
    python3 -I mergekernel/prove.py test      # compare the program with the naive model below on random inputs

Environment (all optional):
    MK_OUT      where builds, proof work and temporary files go  (scratch/mergekernel in the repository; some 7 GB)
    MK_CACHE    rattle-prove's cache of the library's proofs     ($MK_OUT/cache)
    MK_PREFIX   the installed compiler's folder                  (/opt/homebrew/opt/rattle-mpe, or the Cellar's newest)
    MK_RATTLE   the compiler                                     ($MK_PREFIX/bin/rattle)
    MK_SOURCE   the rattle/ source tree that goes with it        ($MK_PREFIX/libexec/rattle)
    MK_THREADS  threads for each step                            (2)
    MK_BIN      the program that `test` runs                     (the proved one if there, else the built one)
    MK_CASES, MK_BAD, MK_SEED   the test's number of valid and malformed inputs, and its seed (4000, 1500, 1)
"""
import glob
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
CRATE = HERE / "crate"
OUT = Path(os.environ.get("MK_OUT", HERE.parent / "scratch" / "mergekernel"))
CACHE = Path(os.environ.get("MK_CACHE", OUT / "cache"))


def prefix():
    given = os.environ.get("MK_PREFIX")
    if given:
        return Path(given)
    found = [Path("/opt/homebrew/opt/rattle-mpe")] + \
        [Path(p) for p in sorted(glob.glob("/opt/homebrew/Cellar/rattle-macos/*"), reverse=True)]
    for p in found:
        if (p / "libexec/rattle/tools/prove/rattle-prove").exists():
            return p
    raise SystemExit("no installed compiler found; set MK_PREFIX")


RATTLE = Path(os.environ.get("MK_RATTLE", prefix() / "bin/rattle")).resolve()
SOURCE = Path(os.environ.get("MK_SOURCE", prefix() / "libexec/rattle")).resolve()
THREADS = os.environ.get("MK_THREADS", "2")
PROVED = OUT / "proved" / "mergekernel"
BUILT = OUT / "built" / "mergekernel"


def env():
    tmp = OUT / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return dict(os.environ, TMPDIR=str(tmp), XDG_CACHE_HOME=str(OUT / "xdg"), RATTLE_STORE=str(OUT / "store"),
                CLANG_MODULE_CACHE_PATH=str(OUT / "clang"), PYTHONDONTWRITEBYTECODE="1")


def run_logged(cmd, log):
    """Runs cmd niced, writing everything to log; returns (exit status, the log's text, seconds)."""
    log.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()
    with open(log, "w") as f:
        status = subprocess.run(["nice", "-n", "10"] + [str(w) for w in cmd], stdout=f, stderr=subprocess.STDOUT,
                                env=env()).returncode
    return status, log.read_text(errors="replace"), time.time() - start


def driver(crates, work, extra):
    CACHE.mkdir(parents=True, exist_ok=True)
    return ["/bin/bash", SOURCE / "tools/prove/rattle-prove", "--rattle", RATTLE, "--source", SOURCE, "--cache", CACHE,
            "--threads", THREADS, "--target", "aarch64-macos", "--work", work, "--verbose"] + extra + crates


def crates_of(folder, program=True):
    words = [f"mergekernel={folder},core"]
    if program:
        words.append(f"mergecli={folder / 'cli'},std,mergekernel")
    return words


def prove():
    PROVED.parent.mkdir(parents=True, exist_ok=True)
    cmd = driver(crates_of(CRATE), OUT / "work" / "prove", ["--output", PROVED])
    status, log, took = run_logged(cmd, OUT / "log" / "prove.log")
    print("\n".join(log.splitlines()[-(8 if status == 0 else 60):]))
    holds = status == 0 and "the verdict holds" in log
    print(f"prove: {'HOLDS' if holds else 'FAILED'} (exit {status}, {took:.0f} s); log {OUT / 'log/prove.log'}")
    return 0 if holds else 1


# name: (file below crate/, text to replace (exactly once), replacement, whether the program crate is needed)
FAULTS = {
    "own-not-compared": ("src/lib.rt", "    if own_s[r] != own_m[r] {\n        return false;\n    }\n", "", False),
    "edge-loop-one-short": ("src/lib.rt", "    while e < reader.len() {\n",
                            "    while e < reader.len() && e + 1 < reader.len() {\n", False),
    "false-alarm": ("src/lib.rt", "if face_s[t] != face_m[t] {", "if face_s[t] != face_m[t] || t == 0 {", False),
    "b-faces-for-a": ("src/lib.rt", "holds_in(own_a, own_m, face_a, face_m, a_reader, a_read, r)",
                      "holds_in(own_a, own_m, face_b, face_m, a_reader, a_read, r)", False),
    "neither-counts-as-settled": ("src/lib.rt", "b_reader, b_read, r) == 0 {", "b_reader, b_read, r) == 1 {", False),
    "main-skips-a-range-check": ("cli/src/main.rt", "!all_below(a_read, n) || ", "", True),
}


def faults(names):
    refused_all = True
    for name in names or FAULTS:
        file, old, new, program = FAULTS[name]
        folder = OUT / "faults" / name
        if folder.exists():
            shutil.rmtree(folder)
        shutil.copytree(CRATE, folder / "crate")
        target = folder / "crate" / file
        text = target.read_text()
        if text.count(old) != 1:
            raise SystemExit(f"{name}: the text to replace occurs {text.count(old)} times in {file}")
        target.write_text(text.replace(old, new))
        cmd = driver(crates_of(folder / "crate", program), folder / "work", ["--prove-only"])
        status, log, took = run_logged(cmd, OUT / "log" / f"fault-{name}.log")
        crate = "mergecli" if program else "mergekernel"
        # Only a refused proof counts: a crate that does not compile would say nothing.
        refused = status != 0 and f"the theorem step of {crate} failed" in log
        refused_all &= refused
        lines = log.splitlines()
        goals = [l.strip() for l in lines if l.startswith("error") or l.startswith("    goal")]
        print(f"{name}: {'REFUSED' if refused else 'NOT REFUSED AS EXPECTED'} (exit {status}, {took:.0f} s)")
        for l in goals[:12]:
            print(f"    {l[:200]}")
    print("faults:", "all refused" if refused_all else "SOME WERE NOT REFUSED")
    return 0 if refused_all else 1


def build():
    BUILT.parent.mkdir(parents=True, exist_ok=True)
    listing = BUILT.parent / "mergekernel.crates"
    listing.write_text(f"mergekernel {CRATE}/src/lib.rt core\nmergecli {CRATE}/cli/src/main.rt std mergekernel\n")
    status, log, took = run_logged([RATTLE.parent / "rattle-mac", listing, "-o", BUILT], OUT / "log" / "build.log")
    print("\n".join(log.splitlines()[-8:]))
    print(f"build (no proofs): exit {status}, {took:.0f} s; program {BUILT}")
    return status


# --------------------------------------------------------------------------------------------- the naive model

def model(data):
    """What the program should print for these bytes, or None if it should refuse them."""
    if len(data) > 16777216 or any(c not in b"0123456789 \t\r\n" for c in data):
        return None
    nums = [int(w) for w in data.split()]
    if any(x >= 2 ** 32 for x in nums) or len(nums) < 3:
        return None
    n, ma, mb = nums[:3]
    if len(nums) != 3 + 6 * n + 2 * ma + 2 * mb:
        return None
    pos = 3

    def take(k):
        nonlocal pos
        pos += k
        return nums[pos - k:pos]

    own_a, own_b, own_m, face_a, face_b, face_m = (take(n) for _ in range(6))
    a = list(zip(take(ma), take(ma)))
    b = list(zip(take(mb), take(mb)))
    if any(x >= n or y >= n for x, y in a + b):
        return None

    def holds(own, face, edges, r):
        return own_m[r] == own[r] and all(face_m[t] == face[t] for s, t in edges if s == r)

    codes = [1 if own_m[r] == 0 else 2 if holds(own_a, face_a, a, r) else 3 if holds(own_b, face_b, b, r) else 0
             for r in range(n)]
    return "".join(map(str, codes)) + "\n" + ("not settled" if 0 in codes else "settled") + "\n"


def valid_case(rng):
    n = rng.choice([0, 1, 1, 2, 2, 3, 3, 4, 5, 6, 8, 12, 40])
    ids = rng.choice([[0, 1, 2], [1, 2], [0, 7, 4294967295], [1, 2, 3, 4, 5]])
    own_a, own_b, face_a, face_b = ([rng.choice(ids) for _ in range(n)] for _ in range(4))
    if rng.random() < 0.5:
        own_b = [x if rng.random() < 0.7 else rng.choice(ids) for x in own_a]
        face_b = [x if rng.random() < 0.7 else rng.choice(ids) for x in face_a]
    # A merge that mostly takes one side or the other, so that every code comes up often.
    own_m = [rng.choice([own_a[i], own_a[i], own_b[i], own_b[i], rng.choice(ids)]) for i in range(n)]
    face_m = [rng.choice([face_a[i]] * 3 + [face_b[i]] * 2 + [rng.choice(ids)]) for i in range(n)]
    edges = []
    for _ in range(2):
        m = rng.randrange(0, 2 * n + 1) if n else 0
        edges.append(([rng.randrange(n) for _ in range(m)], [rng.randrange(n) for _ in range(m)]))
    (ar, at), (br, bt) = edges
    return [n, len(ar), len(br)], [own_a, own_b, own_m, face_a, face_b, face_m, ar, at, br, bt]


def text_of(rng, counts, arrays):
    words = [str(x) for x in counts + [x for a in arrays for x in a]]
    return "".join(w + rng.choice([" ", " ", "\n", "\t", "  ", "\r\n"]) for w in words).encode()


def bad_case(rng):
    """A valid input with one thing wrong. Returns the kind and the bytes; the model must refuse it."""
    while True:
        counts, arrays = valid_case(rng)
        n = counts[0]
        good = text_of(rng, counts, arrays)
        words = good.split()
        kind = rng.choice(["empty", "short-header", "truncated", "extra", "letter", "negative", "too-big", "range",
                           "counts", "huge-counts", "binary", "punctuation"])
        if kind == "empty":
            data = rng.choice([b"", b" \n", b"\n\n"])
        elif kind == "short-header":
            data = b" ".join(words[:rng.randrange(1, 3)])
        elif kind == "truncated":
            data = b" ".join(words[:-1])
        elif kind == "extra":
            data = good + b" %d" % rng.randrange(5)
        elif kind == "letter":
            at = rng.randrange(len(good) + 1)
            data = good[:at] + rng.choice([b"x", b"e", b"O"]) + good[at:]
        elif kind == "negative":
            i = rng.randrange(len(words))
            data = b" ".join(words[:i] + [b"-1"] + words[i + 1:])
        elif kind == "too-big":
            i = rng.randrange(len(words))
            big = rng.choice([b"4294967296", b"18446744073709551617", b"9" * 40])
            data = b" ".join(words[:i] + [big] + words[i + 1:])
        elif kind == "range":
            full = [a for a in (6, 7, 8, 9) if arrays[a]]
            if not full:
                continue
            a = rng.choice(full)
            arrays[a][rng.randrange(len(arrays[a]))] = rng.choice([n, n + 1, 4294967295])
            data = text_of(rng, counts, arrays)
        elif kind == "counts":
            i = rng.randrange(3)
            counts[i] += rng.choice([1, 2])
            data = text_of(rng, counts, arrays)
        elif kind == "huge-counts":
            counts[rng.randrange(3)] = rng.choice([4294967295, 2147483648])
            data = text_of(rng, counts, arrays)
        elif kind == "binary":
            data = good + bytes([rng.choice([0, 11, 12, 128, 255])])
        else:
            at = rng.randrange(len(good) + 1)
            data = good[:at] + rng.choice([b",", b".", b"+", b"-"]) + good[at:]
        if model(data) is None:
            return kind, data


def test():
    binary = Path(os.environ.get("MK_BIN") or (PROVED if PROVED.exists() else BUILT))
    if not binary.exists():
        raise SystemExit(f"no program at {binary}; run `prove` or `build` first")
    cases, bad = int(os.environ.get("MK_CASES", 4000)), int(os.environ.get("MK_BAD", 1500))
    rng = random.Random(int(os.environ.get("MK_SEED", 1)))
    wrong, codes, verdicts, kinds = [], {c: 0 for c in "0123"}, {"settled": 0, "not settled": 0}, {}

    def run(data):
        return subprocess.run([str(binary)], input=data, capture_output=True, timeout=60)

    start = time.time()
    for i in range(cases):
        counts, arrays = valid_case(rng)
        data = text_of(rng, counts, arrays)
        want = model(data)
        p = run(data)
        if want is None or p.returncode != 0 or p.stdout.decode() != want:
            wrong.append(("valid", data, p.returncode, p.stdout))
            continue
        line, verdict = want.splitlines()
        for c in line:
            codes[c] += 1
        verdicts[verdict] += 1
    for i in range(bad):
        kind, data = bad_case(rng)
        p = run(data)
        kinds[kind] = kinds.get(kind, 0) + 1
        if p.returncode != 2 or p.stdout or not p.stderr:
            wrong.append((kind, data, p.returncode, p.stdout))
    print(f"program {binary}")
    print(f"valid inputs: {cases}; codes {codes}; verdicts {verdicts}")
    print(f"malformed inputs: {bad}; kinds {dict(sorted(kinds.items()))}")
    for w in wrong[:5]:
        print("DIFFERS:", w[0], w[1][:300], "exit", w[2], w[3][:100])
    print(f"test: {len(wrong)} differences in {cases + bad} inputs ({time.time() - start:.0f} s)")
    return 1 if wrong else 0


def main(argv):
    commands = {"prove": prove, "build": build, "test": test}
    if argv[:1] == ["faults"]:
        return faults(argv[1:])
    if len(argv) != 1 or argv[0] not in commands:
        print(__doc__)
        return 2
    return commands[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
