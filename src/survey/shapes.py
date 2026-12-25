"""How much of the standard library's code repeats, by the hashes of shared/hashing.py.

    shapes.py      every function and method of the installed library: its checking tree, without the project

Counts functions with equal exact hashes, with equal shape hashes (equal up to a rename of locals), and the subtrees
that a store keeps once. The library is read as text, never imported or run.
"""
import collections
import os
import sys
import sysconfig
import time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
from survey import Library, units
from pyport import loose
from shared import hashing

if __name__ == "__main__":
    t = time.perf_counter()
    lib = Library(sysconfig.get_path("stdlib"))
    exact, shape, store, n = collections.Counter(), collections.Counter(), hashing.Store(), 0
    for m in sorted(lib.mods.values(), key=lambda m: m.name):
        mod = loose.Module(m.tree)
        for name, fn, _ in units(m):
            f = loose.function(mod, fn, name)
            f.constants = {}                     # the module's constants are context, not code
            exact[hashing.exact(f.body)] += 1
            shape[hashing.shape(f)] += 1
            store.add(f.body)
            n += 1
    same = lambda c: sum(v for v in c.values() if v > 1)
    print(f"functions {n}; distinct bodies by exact hash {len(exact)}, by shape hash {len(shape)}")
    print(f"functions whose exact body occurs more than once: {same(exact)}; whose shape does: {same(shape)}")
    print(f"subtrees with something under them: {store.seen}, kept once: {len(store.kept)} ({100 * len(store.kept) / store.seen:.1f}%)")
    print(f"{time.perf_counter() - t:.0f} s")
