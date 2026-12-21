"""Kotlin source from the PSI JSON of ktdump.py. Whitespace and comments are gone from the JSON, so this prints the
tokens again with one space between them, and a newline wherever the source had one (Kotlin is newline-sensitive).

Inside a string template every token is printed exactly as it stands with nothing between, since a space there would
be text; the expression of a `${...}` entry is printed as code again. A few tokens must touch their neighbour, as a
space would change their meaning: the `@` of an annotation or label, a postfix operator, and the like (GLUE_*).
The result is not the original text; the round trip (ktround.py) asks that it parses to the same tree.
"""

RAW = {"SHORT_STRING_TEMPLATE_ENTRY", "LITERAL_STRING_TEMPLATE_ENTRY", "ESCAPE_STRING_TEMPLATE_ENTRY"}


FAULTS = ("nonl", "noglue", "dropcast")     # planted faults of the printer, for the fault run; None in normal use


def tokens(node, out, glue=False, parent=None, first=False, fault=None):
    """Append (text, newline before, glue) for each leaf. glue: printed right after the previous token, with nothing
    between. Only the first leaf of a node takes the node's own glue."""
    if "c" not in node:
        out.append((node["x"], node["nl"], glue))
        return
    t, kids = node["t"], node["c"]
    if fault == "dropcast" and t == "BINARY_WITH_TYPE":       # `x as T` printed as `x`
        kids = kids[:1]
    for i, c in enumerate(kids):
        g = glue if i == 0 else False
        if t in RAW or t == "LABEL":
            g = g if i == 0 else True                    # text of a template, `@name` of a label
        elif t == "STRING_TEMPLATE":
            g = g if i == 0 else True                    # the template's parts and its closing quote
        elif t == "LONG_STRING_TEMPLATE_ENTRY":
            g = True if i == 0 else False                # `${` touches the text before; the expression is code
        elif t == "LABEL_QUALIFIER" and i == 0:
            g = glue or not (parent == "LABELED_EXPRESSION" and first)    # `return@l`, `this@C`, but `l@ for`
        elif t in ("ANNOTATION_ENTRY", "ANNOTATION") and i > 0:
            g = True                                     # `@Name(args)`, `@file:Name`, `@[A B]`
        tokens(c, out, g and fault != "noglue", t, i == 0, fault)


def render(tree, fault=None):
    out = []
    tokens(tree, out, fault=fault)
    parts = []
    for i, (x, nl, glue) in enumerate(out):
        if i and not glue:
            parts.append("\n" if nl and fault != "nonl" else " ")
        parts.append(x)
    return "".join(parts) + "\n"
