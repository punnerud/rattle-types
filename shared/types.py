"""Declared types: what an annotation or a library stub says a value is. Language-neutral; an adapter reads its
language's annotations into these. A declared type is a claim: whatever is concluded from one carries the claim's
assumption (class `declared` for a written annotation, `stub` for a library stub).

Only what the checker has a kind for is kept (tree.KINDS). A type that this cannot say exactly is `any`: nothing is
claimed, and nothing follows from it. An approximation in the other direction (a union taken for one member, an
optional value taken as always there) would be unsound.
"""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Ty:
    kind: str = "any"         # one of tree.KINDS; any: nothing is claimed
    opt: bool = False         # the value may also be none
    items: tuple = None       # a tuple of known shape: the type of each item
    item: object = None       # each item of a list, set or tuple of any length; each value of a map
    cls: str = None           # kind other: an instance of this class, by the adapter's name for it; its attributes and
                              # methods are asked of Function.claims.member
    keys: tuple = None        # a map: keys that it always has

    def known(self):
        return self.kind != "any"

    def sure(self):
        """The same type for a value that is known not to be none."""
        return replace(self, opt=False) if self.opt else self


ANY = Ty()


def join(types):
    """One type that every one of these fits, or ANY."""
    types = list(types)
    if not types or any(not t.known() for t in types):
        return ANY
    opt = any(t.opt or t.kind == "none" for t in types)
    rest = [t.sure() for t in types if t.kind != "none"]
    if not rest:
        return Ty("none")
    first = rest[0]
    if all(t == first for t in rest):
        return replace(first, opt=opt)
    if {t.kind for t in rest} <= {"int", "bool"}:
        return Ty("int", opt)
    if len({t.kind for t in rest}) == 1 and first.kind != "other":
        shapes = {len(t.items) if t.items is not None else None for t in rest}
        items = None
        if first.kind == "tuple" and len(shapes) == 1 and None not in shapes:
            items = tuple(join(col) for col in zip(*(t.items for t in rest)))
        item = join([t.item for t in rest]) if all(t.item is not None for t in rest) else None
        keys = None
        if all(t.keys is not None for t in rest):
            keys = tuple(sorted(set(rest[0].keys).intersection(*(t.keys for t in rest[1:])))) or None
        return Ty(first.kind, opt, items, item if item is not None and item.known() else None, None, keys)
    return ANY
