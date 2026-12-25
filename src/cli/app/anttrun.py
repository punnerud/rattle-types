"""AnTT, the proof checker, when the caller has one: `--antt PATH`.

AnTT is not inside the zipapp. Without it nothing is judged locally and a plan stays `planned`. With it, every
plan goes to the kernel and only its yes makes `proved (local)`; a plan that it refuses becomes `unknown`
(shared/demand.py). The theorems are stated against the lemmas of this repository's antt/src, which the zipapp
carries as data and writes to a work folder, and against Rattle's libraries, which it does not carry: they are
read from a checkout of Rattle (`--rattle DIR`, or the environment variable, or found above the binary).

`shared/prove.py`'s `Antt` builds its project with paths relative to a checkout of this repository beside one of
Rattle. A zipapp has no such place, so this class sets the same fields with absolute paths of its own
(cli/NOTES.md lists this among the workarounds).
"""
import json
import os
import shutil

from shared import check as K
from shared import prove as P

from . import info, source


def find_rattle(binary, given=None, env=None):
    """The checkout of Rattle whose libraries the theorems import: the folder that holds antt/lib and
    rattle/logic/semantics/integers."""
    env = os.environ if env is None else env
    ok = lambda d: os.path.isdir(os.path.join(d, "antt", "lib")) and os.path.isdir(os.path.join(d, "rattle", "logic", "semantics", "integers"))
    for d in (given, env.get(info.ENV_RATTLE)):
        if d:
            if not ok(d):
                raise source.UsageError(f"{d} is not a checkout of Rattle: antt/lib and rattle/logic/semantics/integers are expected in it")
            return os.path.abspath(d)
    d = os.path.dirname(os.path.abspath(binary))
    for _ in range(8):
        if ok(d):
            return d
        d = os.path.dirname(d)
    raise source.UsageError(f"--antt needs Rattle's libraries: give --rattle DIR (a checkout of Rattle) or set {info.ENV_RATTLE}")


class Local(P.Antt):
    """A kernel for one run. Everything it writes is below `work`, which is removed by `close`."""

    def __init__(self, binary, rattle, work):
        if not os.path.isfile(binary):
            raise source.UsageError(f"--antt {binary}: no such file")
        self.work = os.path.abspath(work)
        self.folder, self.low, self.antt, self.build = os.path.join(self.work, "proj"), [], os.path.abspath(binary), None
        self.env = {**os.environ, "ANTT_CACHE_DIR": os.environ.get("ANTT_CACHE_DIR") or os.path.join(self.work, "cache")}
        lemmas = os.path.join(self.work, "pyport")
        for d in (os.path.join(lemmas, "src"), os.path.join(self.folder, "src")):
            os.makedirs(d, exist_ok=True)
        for name in info.LEMMAS:
            with open(os.path.join(lemmas, "src", name), "wb") as f:
                f.write(info.data("antt/" + name))
        with open(os.path.join(lemmas, "src", "Lib.antt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(f"pub mod {name.removesuffix('.antt')}\n" for name in info.LEMMAS))
        mounts = {"std": os.path.join(rattle, "antt", "lib"), "native": os.path.join(rattle, "antt", "lib", "native"),
                  "RattleIntegers": os.path.join(rattle, "rattle", "logic", "semantics", "integers")}
        for folder, name, more in ((lemmas, "pyport", {}), (self.folder, "obligations", {"pyport": lemmas})):
            with open(os.path.join(folder, "antt-project.json"), "w", encoding="utf-8") as f:
                json.dump({"name": name, "mounts": {**mounts, **more}, "native-extensions": ["nat"]}, f)
        self.count = 0

    def warm(self):
        """Rattle's libraries, once, and proof that the kernel answers at all."""
        name, text = P.theorem([], [("ne", K.Lin(1))])
        try:
            yes = self.accepted("Warm", {name: text}, 600)
        except (OSError, RuntimeError) as e:
            raise source.UsageError(f"--antt {self.antt}: the checker did not answer: {e}") from None
        if name not in yes:
            raise source.UsageError(f"--antt {self.antt}: the checker did not accept the test theorem (1 != 0), so its answers are not used")

    def module_name(self, d):
        self.count += 1
        return f"F{self.count:05}"

    def header(self):
        return {"path": source.shown(self.antt), "kernel_build": self.build}

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)
