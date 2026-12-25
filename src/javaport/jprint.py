"""Java source from the javac tree that jvm/TreeDump.java prints.

The printer reads only the JSON, so a round trip (source, tree, printed source, tree again) shows that the JSON holds
all of the tree. Layout and comments are not in the tree and do not come back; the tree must.

javac keeps parentheses as nodes, so nothing here needs to know precedence. Two things the parser does need care:
`-5` with a decimal literal is folded into one literal, so an operand of unary minus is printed in hex, which is
never folded; and a negative literal (from `0xFFFFFFFF` or a folded `-5`) is printed in hex as well.
"""
import struct

BINARY = {"PLUS": "+", "MINUS": "-", "MULTIPLY": "*", "DIVIDE": "/", "REMAINDER": "%", "LEFT_SHIFT": "<<",
          "RIGHT_SHIFT": ">>", "UNSIGNED_RIGHT_SHIFT": ">>>", "LESS_THAN": "<", "GREATER_THAN": ">", "LESS_THAN_EQUAL": "<=",
          "GREATER_THAN_EQUAL": ">=", "EQUAL_TO": "==", "NOT_EQUAL_TO": "!=", "AND": "&", "XOR": "^", "OR": "|",
          "CONDITIONAL_AND": "&&", "CONDITIONAL_OR": "||"}
COMPOUND = {k + "_ASSIGNMENT": v + "=" for k, v in BINARY.items() if k in (
    "PLUS", "MINUS", "MULTIPLY", "DIVIDE", "REMAINDER", "LEFT_SHIFT", "RIGHT_SHIFT", "UNSIGNED_RIGHT_SHIFT", "AND", "XOR", "OR")}
PREFIX = {"PREFIX_INCREMENT": "++", "PREFIX_DECREMENT": "--", "UNARY_MINUS": "-", "UNARY_PLUS": "+",
          "BITWISE_COMPLEMENT": "~", "LOGICAL_COMPLEMENT": "!"}
POSTFIX = {"POSTFIX_INCREMENT": "++", "POSTFIX_DECREMENT": "--"}
LITERALS = {"INT_LITERAL", "LONG_LITERAL", "FLOAT_LITERAL", "DOUBLE_LITERAL", "CHAR_LITERAL", "STRING_LITERAL",
            "BOOLEAN_LITERAL", "NULL_LITERAL"}
CLASSES = {"CLASS": "class", "INTERFACE": "interface", "ENUM": "enum", "RECORD": "record", "ANNOTATION_TYPE": "@interface"}
ORDER = ["public", "protected", "private", "abstract", "static", "final", "transient", "volatile", "synchronized",
         "native", "strictfp", "default", "sealed", "non-sealed", "value"]


class Cannot(Exception):
    """A node this printer does not know: the round trip reports it as the reason."""


def char_escape(c, quote):
    table = {8: "\\b", 9: "\\t", 10: "\\n", 12: "\\f", 13: "\\r", 34: '\\"' if quote == '"' else '"',
             39: "\\'" if quote == "'" else "'", 92: "\\\\"}
    if c in table:
        return table[c]
    if 32 <= c < 127:
        return chr(c)
    if c < 256:
        return "\\%03o" % c
    return "\\u%04x" % c


def utf16(s):
    """The UTF-16 code units of a string: Java's chars, lone surrogates too."""
    b = s.encode("utf-16-le", "surrogatepass")
    return struct.unpack("<%dH" % (len(b) // 2), b)


class Printer:
    def __init__(self, cut_casts=False):
        self.out = []
        self.depth = 0
        self.cut_casts = cut_casts       # a planted fault: the printer drops every cast

    # ---- output
    def line(self, text):
        self.out.append("    " * self.depth + text)

    def text(self):
        return "\n".join(self.out) + "\n"

    # ---- the unit
    def unit(self, u):
        for a in u.get("packageAnnotations") or []:
            self.line(self.e(a))
        if u.get("packageName"):
            self.line(f"package {self.e(u['packageName'])};")
        for i in u["imports"]:
            if i.get("isModule"):
                self.line(f"import module {self.e(i['qualifiedIdentifier'])};")
            else:
                self.line(f"import {'static ' if i['isStatic'] else ''}{self.e(i['qualifiedIdentifier'])};")
        if u.get("module"):
            self.module(u["module"])
        for t in u["typeDecls"]:
            self.member(t, None)
        return self.text()

    def module(self, m):
        anns = " ".join(self.e(a) for a in m["annotations"])
        self.line(f"{anns + ' ' if anns else ''}{'open ' if m['moduleType'] == 'OPEN' else ''}module {self.e(m['name'])} {{")
        self.depth += 1
        for d in m["directives"]:
            k = d["k"]
            if k == "REQUIRES":
                self.line(f"requires {'transitive ' if d['isTransitive'] else ''}{'static ' if d['isStatic'] else ''}{self.e(d['moduleName'])};")
            elif k in ("EXPORTS", "OPENS"):
                to = d["moduleNames"]
                self.line(f"{k.lower()} {self.e(d['packageName'])}{' to ' + ', '.join(map(self.e, to)) if to else ''};")
            elif k == "USES":
                self.line(f"uses {self.e(d['serviceName'])};")
            elif k == "PROVIDES":
                self.line(f"provides {self.e(d['serviceName'])} with {', '.join(map(self.e, d['implementationNames']))};")
            else:
                raise Cannot(k)
        self.depth -= 1
        self.line("}")

    def mods(self, m):
        out = [self.e(a) for a in m["annotations"]]
        flags = m["flags"]
        unknown = set(flags) - set(ORDER)
        if unknown:
            raise Cannot(f"modifier {sorted(unknown)}")
        out += [f for f in ORDER if f in flags]
        return " ".join(out) + " " if out else ""

    def tparams(self, ps):
        return f"<{', '.join(map(self.e, ps))}>" if ps else ""

    # ---- declarations
    def member(self, t, cls):
        k = t["k"]
        if k in CLASSES:
            self.cls(t)
        elif k == "METHOD":
            self.method(t, cls)
        elif k == "VARIABLE":
            self.line(self.var(t) + ";")
        elif k == "BLOCK":
            self.block(t, "static " if t["isStatic"] else "")
        elif k == "EMPTY_STATEMENT":
            self.line(";")
        else:
            raise Cannot(f"member {k}")

    def cls(self, c, head=None):
        k = c["k"]
        members = list(c["members"])
        h = head if head is not None else f"{self.mods(c['modifiers'])}{CLASSES[k]} {c['simpleName']}{self.tparams(c['typeParameters'])}"
        if k == "RECORD":
            comps = [m for m in members if m["k"] == "VARIABLE" and "RECORD" in m.get("javac", [])]
            members = [m for m in members if m not in comps]
            h += "(" + ", ".join(self.var(v, component=True) for v in comps) + ")"
        if c.get("extendsClause"):
            h += " extends " + self.e(c["extendsClause"])
        if c["implementsClause"]:
            h += (" extends " if k == "INTERFACE" else " implements ") + ", ".join(map(self.e, c["implementsClause"]))
        if c.get("permitsClause"):
            h += " permits " + ", ".join(map(self.e, c["permitsClause"]))
        self.line(h + " {")
        self.depth += 1
        if k == "ENUM":
            consts = [m for m in members if m["k"] == "VARIABLE" and "ENUM" in m.get("javac", [])]
            members = [m for m in members if m not in consts]
            for i, v in enumerate(consts):
                self.enum_const(v, ";" if i == len(consts) - 1 else ",")
            if not consts:
                self.line(";")
        for m in members:
            self.member(m, c)
        self.depth -= 1
        self.line("}")

    def enum_const(self, v, end):
        init = v["initializer"]
        anns = " ".join(self.e(a) for a in v["modifiers"]["annotations"])     # its flags are implicit
        head = (anns + " " if anns else "") + v["name"]
        if init["arguments"]:
            head += "(" + ", ".join(map(self.e, init["arguments"])) + ")"
        if init.get("classBody"):
            self.anon(init["classBody"], head, end)
        else:
            self.line(head + end)

    def anon(self, body, head, end=""):
        self.line(head + " {")
        self.depth += 1
        for m in body["members"]:
            self.member(m, body)
        self.depth -= 1
        self.line("}" + end)

    def method(self, m, cls):
        flags = m.get("javac", [])
        name = cls["simpleName"] if m["name"] == "<init>" else m["name"]
        h = self.mods(m["modifiers"]) + (self.tparams(m["typeParameters"]) + " " if m["typeParameters"] else "")
        if m["returnType"] is not None:
            h += self.e(m["returnType"]) + " "
        h += name
        if "COMPACT_RECORD_CONSTRUCTOR" not in flags:
            ps = [self.var(p) for p in m["parameters"]]
            r = m.get("receiverParameter")
            if r:
                ps.insert(0, f"{self.mods(r['modifiers'])}{self.e(r['type'])} {self.e(r['nameExpression'])}")
            h += "(" + ", ".join(ps) + ")"
        if m["throws"]:
            h += " throws " + ", ".join(map(self.e, m["throws"]))
        if m.get("defaultValue") is not None:
            h += " default " + self.e(m["defaultValue"])
        if m["body"] is None:
            self.line(h + ";")
        else:
            self.block(m["body"], h + " ")

    def var(self, v, typed=True, component=False):
        """A variable declaration without the `;`. typed=False: a later declarator of a list, the name only.
        component: of a record, whose flags are implicit."""
        flags = v.get("javac", [])
        head = self.mods({**v["modifiers"], "flags": []} if component else v["modifiers"])
        t = v["type"]
        if not typed:
            head = ""
        elif "var" in flags:
            head += "var "
        elif t is not None:
            if "VARARGS" in flags:
                if t["k"] != "ARRAY_TYPE":
                    raise Cannot("varargs without an array type")
                head += self.e(t["type"]) + "... "
            else:
                head += self.e(t) + " "
        if v.get("nameExpression") is not None and v["name"] == "this":
            name = self.e(v["nameExpression"])
        else:
            name = v["name"]
        init = v.get("initializer")
        return head + name + (" = " + self.e(init) if init is not None else "")

    # ---- statements
    def block(self, b, head=""):
        self.line(head + "{")
        self.depth += 1
        for s in b["statements"]:
            self.stmt(s)
        self.depth -= 1
        self.line("}")

    def body(self, s, head):
        """head, then a statement as the body of if, for, while."""
        if s["k"] == "BLOCK":
            self.block(s, head + " ")
        else:
            self.line(head)
            self.depth += 1
            self.stmt(s)
            self.depth -= 1

    def decls(self, vs):
        """A list of declarations that share one type, as in `for (int i = 0, j = 1; ..)`."""
        if not vs:
            return ""
        first = self.var(vs[0])
        rest = []
        base = vs[0]["type"]
        for v in vs[1:]:
            t, dims = v["type"], 0
            while t != base and t is not None and t["k"] == "ARRAY_TYPE":
                t, dims = t["type"], dims + 1
            if t != base:
                raise Cannot("declarations of different types in one list")
            s = self.var(v, typed=False)
            if dims:
                name, eq, init = s.partition(" = ")
                s = name + "[]" * dims + (" = " + init if eq else "")
            rest.append(s)
        return ", ".join([first, *rest])

    def stmt(self, s):
        k = s["k"]
        e = self.e
        if k == "BLOCK":
            self.block(s)
        elif k == "EMPTY_STATEMENT":
            self.line(";")
        elif k == "EXPRESSION_STATEMENT":
            self.line(e(s["expression"]) + ";")
        elif k == "VARIABLE":
            self.line(self.var(s) + ";")
        elif k in CLASSES:
            self.cls(s)
        elif k == "IF":
            self.body(s["thenStatement"], f"if {e(s['condition'])}")
            if s["elseStatement"] is not None:
                self.body(s["elseStatement"], "else")
        elif k == "WHILE_LOOP":
            self.body(s["statement"], f"while {e(s['condition'])}")
        elif k == "DO_WHILE_LOOP":
            self.body(s["statement"], "do")
            self.line(f"while {e(s['condition'])};")
        elif k == "FOR_LOOP":
            init = s["initializer"]
            if init and all(x["k"] == "VARIABLE" for x in init):
                i = self.decls(init)
            else:
                i = ", ".join(e(x["expression"]) for x in init)
            c = e(s["condition"]) if s["condition"] is not None else ""
            u = ", ".join(e(x["expression"]) for x in s["update"])
            self.body(s["statement"], f"for ({i}; {c}; {u})")
        elif k == "ENHANCED_FOR_LOOP":
            self.body(s["statement"], f"for ({self.var(s['variable'])} : {e(s['expression'])})")
        elif k == "LABELED_STATEMENT":
            self.body(s["statement"], f"{s['label']}:")
        elif k == "SWITCH":
            self.switch(s, "")
        elif k == "TRY":
            res = s["resources"]
            head = "try"
            if res:
                head += " (" + "; ".join(self.var(r) if r["k"] == "VARIABLE" else e(r) for r in res) + ")"
            self.block(s["block"], head + " ")
            for c in s["catches"]:
                self.block(c["block"], f"catch ({self.var(c['parameter'])}) ")
            if s["finallyBlock"] is not None:
                self.block(s["finallyBlock"], "finally ")
        elif k == "SYNCHRONIZED":
            self.block(s["block"], f"synchronized {e(s['expression'])} ")
        elif k == "THROW":
            self.line(f"throw {e(s['expression'])};")
        elif k == "RETURN":
            self.line("return" + (" " + e(s["expression"]) if s["expression"] is not None else "") + ";")
        elif k in ("BREAK", "CONTINUE"):
            self.line(k.lower() + (" " + s["label"] if s["label"] else "") + ";")
        elif k == "YIELD":
            self.line(f"yield {e(s['value'])};")
        elif k == "ASSERT":
            self.line(f"assert {e(s['condition'])}" + (f" : {e(s['detail'])}" if s["detail"] is not None else "") + ";")
        else:
            raise Cannot(f"statement {k}")

    def switch(self, s, end):
        self.line(f"switch {self.e(s['expression'])} {{")
        self.depth += 1
        for c in s["cases"]:
            labels = c["labels"]
            if len(labels) == 1 and labels[0]["k"] == "DEFAULT_CASE_LABEL":
                head = "default"
            else:
                head = "case " + ", ".join(self.label(x) for x in labels)
            if c.get("guard") is not None:
                head += " when " + self.e(c["guard"])
            if c["caseKind"] == "RULE":
                b = c["body"]
                if b["k"] == "BLOCK":
                    self.block(b, head + " -> ")
                elif b["k"] == "EXPRESSION_STATEMENT":
                    self.line(f"{head} -> {self.e(b['expression'])};")
                elif b["k"] == "THROW":
                    self.line(f"{head} -> throw {self.e(b['expression'])};")
                else:
                    self.line(f"{head} -> {self.e(b)};")
            else:
                self.line(head + ":")
                self.depth += 1
                for x in c["statements"]:
                    self.stmt(x)
                self.depth -= 1
        self.depth -= 1
        self.line("}" + end)

    def label(self, x):
        k = x["k"]
        if k == "CONSTANT_CASE_LABEL":
            return self.e(x["constantExpression"])
        if k == "PATTERN_CASE_LABEL":
            return self.e(x["pattern"])
        if k == "DEFAULT_CASE_LABEL":
            return "default"
        raise Cannot(f"case label {k}")

    # ---- expressions, as text. A statement inside one (a lambda's block, a class body, a switch) is printed on lines
    def nested(self, f):
        """Text of lines made by f, joined with newlines, at the current depth."""
        saved, self.out = self.out, []
        f()
        got, self.out = self.out, saved
        return "\n".join(got).strip()

    def e(self, x, parent=None):
        if x is None:
            raise Cannot("missing expression")
        k = x["k"]
        e = self.e
        if k == "IDENTIFIER":
            return x["name"]
        if k == "MEMBER_SELECT":
            return f"{e(x['expression'])}.{x['identifier']}"
        if k in LITERALS:
            return self.literal(x, parent)
        if k == "PARENTHESIZED":
            return f"({e(x['expression'])})"
        if k in BINARY:
            return f"{e(x['leftOperand'])} {BINARY[k]} {e(x['rightOperand'])}"
        if k in COMPOUND:
            return f"{e(x['variable'])} {COMPOUND[k]} {e(x['expression'])}"
        if k == "ASSIGNMENT":
            return f"{e(x['variable'])} = {e(x['expression'])}"
        if k in PREFIX:
            inner = e(x["expression"], k)
            op = PREFIX[k]
            return op + (" " if inner[:1] in "+-" and op in "+-++--" else "") + inner
        if k in POSTFIX:
            return e(x["expression"]) + POSTFIX[k]
        if k == "CONDITIONAL_EXPRESSION":
            return f"{e(x['condition'])} ? {e(x['trueExpression'])} : {e(x['falseExpression'])}"
        if k == "TYPE_CAST":
            if self.cut_casts:
                return e(x["expression"])
            return f"({e(x['type'])}) {e(x['expression'])}"
        if k == "INSTANCE_OF":
            return f"{e(x['expression'])} instanceof {e(x['pattern'] if x.get('pattern') is not None else x['type'])}"
        if k == "BINDING_PATTERN":
            return self.var(x["variable"])
        if k == "DECONSTRUCTION_PATTERN":
            return f"{e(x['deconstructor'])}({', '.join(map(e, x['nestedPatterns']))})"
        if k == "ANY_PATTERN":
            return "_"
        if k == "ARRAY_ACCESS":
            return f"{e(x['expression'])}[{e(x['index'])}]"
        if k == "METHOD_INVOCATION":
            sel, targs = x["methodSelect"], x["typeArguments"]
            args = "(" + ", ".join(map(e, x["arguments"])) + ")"
            if targs:
                if sel["k"] != "MEMBER_SELECT":
                    raise Cannot("type arguments without a qualifier")
                return f"{e(sel['expression'])}.<{', '.join(map(e, targs))}>{sel['identifier']}{args}"
            return e(sel) + args
        if k == "NEW_CLASS":
            head = (e(x["enclosingExpression"]) + "." if x.get("enclosingExpression") is not None else "") + "new "
            if x["typeArguments"]:
                head += "<" + ", ".join(map(e, x["typeArguments"])) + ">"
            head += e(x["identifier"]) + "(" + ", ".join(map(e, x["arguments"])) + ")"
            if x.get("classBody") is not None:
                return self.nested(lambda: self.anon(x["classBody"], head))
            return head
        if k == "NEW_ARRAY":
            return self.new_array(x)
        if k == "LAMBDA_EXPRESSION":
            ps = x["parameters"]
            implicit = all(p["type"] is None and "var" not in p.get("javac", []) for p in ps)
            if len(ps) == 1 and implicit and not ps[0]["modifiers"]["flags"] and not ps[0]["modifiers"]["annotations"]:
                head = ps[0]["name"]
            else:
                head = "(" + ", ".join(self.var(p) for p in ps) + ")"
            b = x["body"]
            if x["bodyKind"] == "STATEMENT":
                return self.nested(lambda: self.block(b, head + " -> "))
            return f"{head} -> {e(b)}"
        if k == "MEMBER_REFERENCE":
            targs = "<" + ", ".join(map(e, x["typeArguments"])) + ">" if x.get("typeArguments") else ""
            name = "new" if x["mode"] == "NEW" else x["name"]
            return f"{e(x['qualifierExpression'])}::{targs}{name}"
        if k == "SWITCH_EXPRESSION":
            return self.nested(lambda: self.switch(x, ""))
        # types
        if k == "PRIMITIVE_TYPE":
            return x["primitiveTypeKind"].lower()
        if k == "ARRAY_TYPE":
            return e(x["type"]) + "[]"
        if k == "PARAMETERIZED_TYPE":
            return f"{e(x['type'])}<{', '.join(map(e, x['typeArguments']))}>"
        if k == "UNBOUNDED_WILDCARD":
            return "?"
        if k == "EXTENDS_WILDCARD":
            return "? extends " + e(x["bound"])
        if k == "SUPER_WILDCARD":
            return "? super " + e(x["bound"])
        if k == "UNION_TYPE":
            return " | ".join(map(e, x["typeAlternatives"]))
        if k == "INTERSECTION_TYPE":
            return " & ".join(map(e, x["bounds"]))
        if k == "ANNOTATED_TYPE":
            under = x["underlyingType"]
            anns = " ".join(map(e, x["annotations"]))
            if under["k"] == "ARRAY_TYPE":            # String @A [] : the annotations belong to the brackets
                return f"{e(under['type'])} {anns} []"
            if under["k"] == "MEMBER_SELECT":         # java.lang.@A String
                return f"{e(under['expression'])}.{anns} {under['identifier']}"
            return f"{anns} {e(under)}"
        if k == "TYPE_PARAMETER":
            anns = " ".join(map(e, x["annotations"]))
            return (anns + " " if anns else "") + x["name"] + (" extends " + " & ".join(map(e, x["bounds"])) if x["bounds"] else "")
        if k in ("ANNOTATION", "TYPE_ANNOTATION"):
            args = x["arguments"]
            return "@" + e(x["annotationType"]) + ("(" + ", ".join(map(e, args)) + ")" if args else "")
        raise Cannot(f"expression {k}")

    def new_array(self, x):
        e = self.e
        inits = x.get("initializers")
        t = x.get("type")
        if x.get("annotations") or any(x.get("dimAnnotations") or []):
            raise Cannot("annotations on array dimensions")
        if t is None:
            return "{" + ", ".join(map(e, inits or [])) + "}"
        if inits is not None:
            return f"new {e(t)}[]{{{', '.join(map(e, inits))}}}"
        dims = 0
        while t["k"] == "ARRAY_TYPE":
            t, dims = t["type"], dims + 1
        return f"new {e(t)}" + "".join(f"[{e(d)}]" for d in x["dimensions"]) + "[]" * dims

    def literal(self, x, parent):
        lit = x["value"]
        k = x["k"]
        if k == "NULL_LITERAL":
            return "null"
        if isinstance(lit, bool):           # the dumper writes a boolean literal's value as a plain JSON boolean
            return "true" if lit else "false"
        kind, v = lit["lit"], lit["v"]
        if kind in ("int", "long"):
            n = int(v)
            suffix = "L" if kind == "long" else ""
            if n < 0 or parent == "UNARY_MINUS":
                return "0x%x%s" % (n & (0xFFFFFFFF if kind == "int" else 0xFFFFFFFFFFFFFFFF), suffix)
            return f"{n}{suffix}"
        if kind == "double":
            return struct.unpack(">d", bytes.fromhex(v.rjust(16, "0")))[0].hex()
        if kind == "float":
            return struct.unpack(">f", bytes.fromhex(v.rjust(8, "0")))[0].hex() + "f"
        if kind == "char":
            return "'" + char_escape(int(v), "'") + "'"
        if kind == "string":
            return '"' + "".join(char_escape(c, '"') for c in utf16(v)) + '"'
        if kind == "boolean":
            return v
        raise Cannot(f"literal {kind}")


def print_unit(tree, cut_casts=False):
    return Printer(cut_casts).unit(tree)
