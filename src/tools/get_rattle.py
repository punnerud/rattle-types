"""Fetch what the checker needs of Rattle from GitHub: AnTT and the libraries that the theorems import.

    python3 -I tools/get_rattle.py [--into DIR] [--compiler]

No local checkout or build of Rattle is needed. tools/rattle.json pins everything: the libraries by the commit of
rattle-mpe (Rattle for Apple silicon), the binaries by their SHA-256. AnTT comes from the release of attest-trial,
because rattle-mpe's releases have the compiler and not a separate `antt`.

DIR (default: `rattle` beside this repository, where the checker looks) gets the layout of a Rattle checkout. A folder
that this script did not make is never changed. --compiler also fetches Rattle's compiler (117 MB, Mac only), which
only compile/ uses.
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARK = ".rattle-types.json"                                     # what this script put there
ANTT = ("rattle", "build", "cargo-mac", "release", "antt")      # where shared/prove.py looks, on every system
COMPILER = ("bin", "rattle")


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def binary(pin, path):
    if os.path.exists(path) and sha256(path) == pin["sha256"]:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with urllib.request.urlopen(pin["url"], timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    got = sha256(tmp)
    if got != pin["sha256"]:
        os.remove(tmp)
        raise SystemExit(f"{pin['url']} has SHA-256 {got}, not the pinned {pin['sha256']}: not installed")
    os.chmod(tmp, 0o755)
    os.replace(tmp, path)


def libraries(pins, into):
    git = lambda *a: subprocess.run(["git", "-C", into, *a], check=True)
    if not os.path.isdir(os.path.join(into, ".git")):
        git("init", "-q")
        git("remote", "add", "origin", pins["repository"])
    git("sparse-checkout", "set", *pins["folders"])
    git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", pins["commit"])
    git("-c", "advice.detachedHead=false", "checkout", "-q", pins["commit"])


def main(argv):
    into = os.path.abspath(argv[argv.index("--into") + 1]) if "--into" in argv else os.path.join(os.path.dirname(os.path.dirname(REPO)), "rattle")
    with open(os.path.join(REPO, "tools", "rattle.json"), encoding="utf-8") as f:
        pins = json.load(f)
    here = f"{sys.platform}-{platform.machine().lower()}"
    if here not in pins["antt"]:
        raise SystemExit(f"no AnTT is published for {here} (there is one for {', '.join(pins['antt'])}); build it, and set ANTT=/path/to/antt")
    if "--compiler" in argv and here not in pins["compiler"]:
        raise SystemExit(f"no compiler is published for {here}")
    mark = os.path.join(into, MARK)
    if os.path.lexists(into) and not os.path.exists(mark):
        raise SystemExit(f"{into} exists and was not made by this script; it is left alone. Give another folder with --into")
    os.makedirs(into, exist_ok=True)
    with open(mark, "w", encoding="utf-8") as f:
        json.dump({"commit": pins["commit"], "antt": pins["antt"][here]["sha256"]}, f)
    libraries(pins, into)
    binary(pins["antt"][here], os.path.join(into, *ANTT))
    if "--compiler" in argv:
        binary(pins["compiler"][here], os.path.join(into, *COMPILER))
    print(f"Rattle {pins['commit'][:12]} is in {into}\nAnTT: {os.path.join(into, *ANTT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
