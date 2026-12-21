"""Nodes and names that the JVM languages need and shared/tree.py does not have yet.

They are written here so that the lowering is ready; javaport/shared-changes.patch moves them into shared/tree.py,
after which this module only re-exports them. Until then the shared checker cannot read a tree with one of them,
and every site that needs one is reported as "needs shared change", apart from Unknown.
"""
from shared import tree as T

if hasattr(T, "Wrap"):                       # the patch is in
    Wrap = T.Wrap
else:
    @T.node
    class Wrap(T.Loose):
        """The value of e reduced to `bits` bits: signed two's complement, or unsigned (Java's char).
        e is unbounded arithmetic; this node is where a fixed-width language loses the high bits."""
        bits: int
        signed: bool
        e: object

NEW_OPS = ("truncdiv", "truncmod")           # named in shared/tree.py, refused by shared/check.py
NEW_NODES = (Wrap,)
# Rules of the Language that shared refuses today: ints="wrap", index="from_start", bool_is_int=False,
# and errors["shift"] = None (a masked count never fails).


def number_sites(f):
    """Give every node of a lowered function its own place: (line, column, ordinal in walk order). The shared checker
    keys an obligation by (kind, place), and two nodes from one source position (a / b / c starts both divisions at
    `a`; Kotlin's PSI JSON has no positions at all) must not share a key. Places are not part of any hash."""
    for k, n in enumerate(T.walk(f.body)):
        n.at = (*tuple(n.at)[:2], k)
    return f


def needs_shared(node):
    """Why shared cannot read this node today, or None."""
    if isinstance(node, Wrap) and not hasattr(T, "Wrap"):
        return f"fixed-width integer: Wrap({node.bits}{'' if node.signed else ', unsigned'})"
    if isinstance(node, T.Op) and node.op in NEW_OPS and node.op not in T.DIVISIONS:
        return f"{node.op}: division toward zero"
    return None
