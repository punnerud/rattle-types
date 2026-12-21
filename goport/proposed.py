"""Nodes that Go needs and shared/tree.py does not have until two patches are in: javaport/shared-changes.patch
(Wrap) and goport/shared-changes.patch (Reslice, and the primitives cap and append). With the patches this module only
passes shared's own classes on. Without them the lowering, the evaluator and the harness still run, on these stand-ins;
only the checker step of the harness and of coverage.py needs the patched shared part.
"""
from shared import tree as T

PATCHED = hasattr(T, "Wrap") and hasattr(T, "Reslice") and "append" in T.PRIMS

if hasattr(T, "Wrap"):
    Wrap = T.Wrap
else:
    @T.node
    class Wrap(T.Loose):
        """e, an unbounded integer, reduced to `bits` bits: two's complement if signed, else unsigned."""
        bits: int
        signed: bool
        e: object

if hasattr(T, "Reslice"):
    Reslice = T.Reslice
else:
    @T.node
    class Reslice(T.Loose):
        """Go's seq[lo:hi:max]: 0 <= lo <= hi <= max <= cap(seq), never clamped; a part left out is None."""
        seq: object
        lo: object
        hi: object
        max: object


def number_sites(f):
    """Give every node of a lowered function its own place: (line, column, ordinal in walk order). The shared checker
    keys an obligation by (kind, place), and two nodes from one source position (a / b / c starts both divisions at
    `a`) must not share a key. Places are not part of any hash."""
    for k, n in enumerate(T.walk(f.body)):
        n.at = (*tuple(n.at)[:2], k)
    return f
