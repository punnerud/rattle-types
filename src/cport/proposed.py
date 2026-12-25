"""Nodes and fields that C needs and shared/tree.py does not have yet: the `Fits` node (a value that MUST lie in its
width: an obligation, where Java's `Wrap` is a reduction) and `Function.given` (facts that a declaration claims at
entry). cport/shared-changes.patch moves both into shared/; until then they are defined here, the lowering and the
evaluator of this folder use them, and the shared checker cannot read a tree that has one.
"""
from shared import tree as T

Wrap = T.Wrap                                # from javaport's patch, already in the working tree

if hasattr(T, "Fits"):                       # this folder's patch is in
    Fits = T.Fits
else:
    @T.node
    class Fits(T.Loose):
        """e, an unbounded integer that must lie in `bits` bits (two's complement if signed, else unsigned): an
        obligation of kind `kind`. The value is e itself."""
        bits: int
        signed: bool
        e: object
        kind: str = "overflow"

NEW_KINDS = ("overflow",)                    # obligation kinds that shared/tree.OBLIGATIONS lacks today
PATCHED = hasattr(T, "Fits")


def function(name, params, body, given, at):
    """A tree.Function with its entry facts. Without the patch the dataclass has no such field, and they ride along
    as a plain attribute: the evaluator of this folder reads them, the shared checker does not."""
    if PATCHED:
        return T.Function(name, params, body, False, frozenset(), {}, given=tuple(given), at=at)
    f = T.Function(name, params, body, False, frozenset(), {}, at=at)
    f.given = tuple(given)
    return f


def number_sites(f):
    """Give every node of a lowered function its own place: (line, column, ordinal in walk order). The shared checker
    keys an obligation by (kind, place), and two nodes from one source position must not share a key (one C operator
    can carry three obligations). Places are not part of any hash."""
    for k, n in enumerate(T.walk(f.body)):
        n.at = (*tuple(n.at)[:2], k)
    return f


def needs_shared(node):
    """Why shared cannot read this node today, or None."""
    if isinstance(node, Fits) and not PATCHED:
        return f"a value that must fit: Fits({node.bits}{'' if node.signed else ', unsigned'}, {node.kind})"
    return None
