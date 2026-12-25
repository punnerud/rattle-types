"""Python for the shared checker: its rules, and what its builtins do. All of it is trusted.

tests/looser.py runs every entry against CPython on many arguments. A test that fails shows a wrong entry; a test that
passes proves nothing.
"""
import ast
import sys
from shared.tree import Language, Sig

KIND = {"int": "int", "bool": "bool", "float": "float", "str": "text", "bytes": "bytes", "tuple": "tuple", "list": "list",
        "dict": "map", "set": "set", "frozenset": "set"}
GENERIC = {**KIND, "List": "list", "Tuple": "tuple", "Dict": "map", "Set": "set"}


def kind_of(n):
    """The shared kind that an annotation names, or None. What it says is an assumption: Python does not enforce it."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        try:
            n = ast.parse(n.value, mode="eval").body
        except SyntaxError:
            return None
    if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and GENERIC.get(n.value.id) in ("tuple", "list", "map", "set"):
        n = n.value
    return KIND.get(n.id) if isinstance(n, ast.Name) else None


S = Sig
text, octets, listed = S("text"), S("bytes"), S("list")
#            a Sig, or (fewest arguments, most, shared primitive, its data)
FUNCTIONS = {
    "len": (1, 1, "len", None), "range": (1, 3, "range", None), "enumerate": (1, 2, "enumerate", None),
    "zip": (2, 4, "zip", None), "reversed": (1, 1, "reversed", None), "min": (2, 2, "min", None), "max": (2, 2, "max", None),
    "abs": (1, 1, "abs", None), "bool": (1, 1, "truth", None), "int": (1, 1, "int", None),
    "list": (1, 1, "copy", "list"), "tuple": (1, 1, "copy", "tuple"), "sorted": (1, 1, "copy", "list"),
    "isinstance": S("bool"), "issubclass": S("bool"), "callable": S("bool"), "all": S("bool"), "any": S("bool"), "sum": S("any"),
    "id": S("int"), "hash": S("int"), "ord": S("int", value=(0, 0x10FFFF)), "chr": S("text", length=(1, 1)),
    "str": text, "repr": S("text"), "ascii": text, "hex": S("text", length=(3, None)), "bin": S("text", length=(3, None)),
    "oct": S("text", length=(3, None)), "format": text, "float": S("float"), "type": S("other"), "divmod": S("tuple", length=(2, 2)),
    "set": S("set"), "frozenset": S("set"), "dict": S("map"), "bytes": octets, "object": S("other"),
}
EAGER = {"all", "any", "sum", "list", "tuple", "set", "frozenset", "dict", "sorted", "bytes"}

_same = {n: S("{}", length=(0, "self")) for n in ("strip", "lstrip", "rstrip", "removeprefix", "removesuffix")}
_any = {n: S("{}") for n in ("replace", "join", "expandtabs", "center", "ljust", "rjust", "zfill", "lower", "upper", "title", "swapcase", "capitalize", "translate")}
_both = {**_same, **_any, "split": S("list"), "rsplit": S("list"), "splitlines": S("list"), "partition": S("tuple", length=(3, 3)),
         "rpartition": S("tuple", length=(3, 3)), "find": S("int", value=(-1, "self")), "rfind": S("int", value=(-1, "self")),
         "index": S("int", value=(0, "self")), "rindex": S("int", value=(0, "self")), "count": S("int", value=(0, None)),
         **{n: S("bool") for n in ("startswith", "endswith", "isdigit", "isalpha", "isalnum", "isspace", "islower", "isupper", "isascii", "istitle")}}
METHODS = {(kind, name): Sig(s.result.format(kind), s.length, s.value) for kind in ("text", "bytes") for name, s in _both.items()}
# The adapter's own names for a split by a literal that is not empty: at least one part comes back.
METHODS |= {(kind, f"{name} by a literal"): S("list", length=(1, None)) for kind in ("text", "bytes") for name in ("split", "rsplit")}
METHODS |= {("text", "encode"): octets, ("text", "format"): text, ("text", "casefold"): text, ("text", "isidentifier"): S("bool"),
            ("text", "isdecimal"): S("bool"), ("text", "isnumeric"): S("bool"), ("text", "isprintable"): S("bool"),
            ("bytes", "decode"): text, ("bytes", "hex"): text,
            ("list", "append"): S("none", change=("by", 1), keeps=True), ("list", "insert"): S("none", change=("by", 1), keeps=True),
            ("list", "extend"): S("none", change=("more",), keeps=True), ("list", "pop"): S("any", change=("by", -1)),
            ("list", "remove"): S("none", change=("by", -1)), ("list", "clear"): S("none", change=("to", 0)),
            ("list", "reverse"): S("none"), ("list", "sort"): S("none"), ("list", "copy"): S("list", length=("self", "self")),
            ("list", "index"): S("int", value=(0, "self")), ("list", "count"): S("int", value=(0, "self")),
            ("tuple", "index"): S("int", value=(0, "self")), ("tuple", "count"): S("int", value=(0, "self")),
            ("map", "get"): S("any"), ("map", "keys"): S("any"), ("map", "values"): S("any"), ("map", "items"): S("any"),
            ("map", "copy"): S("map"), ("map", "pop"): S("any", change=("any",)), ("map", "clear"): S("none", change=("any",)),
            ("map", "update"): S("none", change=("more",), keeps=True), ("map", "setdefault"): S("any", change=("more",), keeps=True, key=True),
            ("map", "popitem"): S("tuple", length=(2, 2), change=("any",)),
            ("set", "add"): S("none", change=("any",), keeps=True), ("set", "discard"): S("none", change=("any",)),
            ("set", "remove"): S("none", change=("any",))}
# A method of one of these names on a value of unknown type suggests what the value is. That stays an assumption.
ONLY = {n: ("text", "bytes") for n in (*_both, "split by a literal", "rsplit by a literal") if n not in ("index", "count")} | {n: ("list",) for n in ("append", "extend", "insert")} \
    | {n: ("text",) for n in ("encode", "format", "casefold", "isidentifier", "isdecimal", "isnumeric", "isprintable")}

PYTHON = Language(
    name="python", version=".".join(map(str, sys.version_info[:3])), ints="unbounded", index="from_end", text_mod="format",
    bool_is_int=True, division="floor", errors={"divisor": "ZeroDivisionError", "shift": "ValueError", "index": "IndexError", "overflow": None},
    methods=METHODS, only=ONLY)
