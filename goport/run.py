"""Starts a goport script with the right shared part on the path. Python runs it isolated (-I), so nothing but the
standard library, this repository and, if needed, the patched copy is imported:

    python3 -I goport/run.py setup                 the patched copy: HEAD + javaport's patch + goport's patch
    python3 -I goport/run.py harness [options]     and so on for faults, coverage, crosscheck

If the repository's own shared/ has the patches (Wrap, Reslice, the primitive append), it is used. If not, the copy in
scratch/goport/patched is used, which `setup` makes. Nothing outside scratch/goport is written.
"""
import os
import runpy
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRATCH = ROOT / "scratch" / "goport"
PATCHED = SCRATCH / "patched"


def has_patches(root):
    try:
        text = (root / "shared" / "tree.py").read_text()
    except OSError:
        return False
    return "class Wrap(" in text and "class Reslice(" in text


def setup():
    """HEAD's tracked files, then javaport/shared-changes.patch, then goport/shared-changes.patch."""
    import shutil
    if PATCHED.exists():
        shutil.rmtree(PATCHED)
    PATCHED.mkdir(parents=True)
    tar = subprocess.run(["git", "-C", str(ROOT), "archive", "HEAD"], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(PATCHED)], input=tar, check=True)
    for patch in (ROOT / "javaport" / "shared-changes.patch", HERE / "shared-changes.patch"):
        p = subprocess.run(["patch", "-p1", "--verbose", "-i", str(patch)], cwd=PATCHED, capture_output=True, text=True)
        notes = [l for l in p.stdout.splitlines() if "fuzz" in l.lower() or "FAILED" in l or "offset" in l.lower()]
        print(f"{patch.relative_to(ROOT)}: exit {p.returncode}; {len(notes)} hunks with an offset, fuzz or failure")
        for l in notes:
            print("   ", l)
        if p.returncode:
            sys.exit(p.stdout + p.stderr)
    print(f"patched copy: {PATCHED}")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "setup":
        return setup()
    base = ROOT if has_patches(ROOT) else PATCHED
    if not has_patches(base):
        sys.exit("shared/ has no Wrap and Reslice: run `python3 -I goport/run.py setup` first")
    sys.path[:0] = [str(base)] if base == ROOT else [str(base), str(ROOT)]
    os.environ["GOPORT_SHARED"] = str(base)
    sys.argv = [f"goport.{cmd}", *sys.argv[2:]]
    runpy.run_module(f"goport.{cmd}", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
