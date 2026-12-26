"""A syntax tree of any language, read into one small form. The parsers are tree-sitter's; a table (profiles.py) says how a language
names its nodes. Most needs no table, because the shape says it: `left op right`, a prefix, a pair of parentheses around one thing.

Whatever is not known is `Refused`, with its place. Nothing is guessed and nothing is left out in silence.

An expression is ("int", number), ("bool", b), ("text", s), ("none",), ("var", name), ("bin", op, l, r), ("un", op, e), ("and"|"or", l, r),
("if", c, a, b), ("call", name, args), ("method", e, name, args), ("index", e, i), ("list", items), each with its node last.
A statement is ("set", target, e), ("aug", target, op, e), ("if", c, then, else), ("while", c, body, step), ("range", name, low, high, whether high
is in, body), ("each", name, e, body), ("return", e or None), ("break",), ("continue",), ("stop",), ("do", e), ("push", e, item), each with its node last.
"""
import re


FITS_IN = ("go", "rust", "swift", "zig")      # a number that is written out takes its type from where it stands, and one that does not fit is no program


class Refused(Exception):
    def __init__(self, n, why):
        self.at, self.why = place(n), why
        super().__init__(why)


def place(n):
    """(line, column) from 1 and 0, as Python's ast counts."""
    return (n.start_point[0] + 1, n.start_point[1]) if n is not None else (0, 0)


def text(n):
    return n.text.decode("utf-8", "replace")


# What a node type means. The names are shared by many grammars, so one table serves most languages
ROLES = {
    "block": "block statement_block compound_statement body_statement do then braced_expression statements statement_list control_structure_body function_body "
             "do_group script_block script_block_body template_body body",
    "if": "if_statement if_expression if elseif_clause elsif elif_clause else_if_clause conditional_statement if_modifier unless",
    "else": "else_clause else else_statement",
    "while": "while_statement while_expression while loop_statement",
    "for": "for_statement cstyle_for_statement for_expression for do_loop_statement foreach_statement for_range_loop enhanced_for_statement for_in_statement foreach",
    "return": "return_statement return return_expression jump_expression control_transfer_statement",
    "break": "break_statement break break_expression loopctrl_expression last_expression",
    "continue": "continue_statement continue next continue_expression",
    "stop": "throw_statement throw_expression raise_statement throw",
    "expr": "expression_statement pipeline pipeline_chain expression_list statement argument value_argument parenthesized_expression",
    "decl": "lexical_declaration variable_declaration local_declaration_statement declaration let_declaration property_declaration var_definition val_definition "
            "local_variable_declaration short_var_declaration variable_declarator init_declarator initialized_variable_definition var_declaration",
    "assign": "assignment_expression assignment assignment_statement augmented_assignment_expression augmented_assignment operator_assignment compound_assignment_expr",
    "count": "update_expression postfix_unary_expression inc_statement dec_statement postfix_expression postinc_expression post_increment_expression "
             "prefix_unary_expression preinc_expression pre_increment_expression",
    "call": "call_expression call function_call_expression invocation_expression function_call method_invocation func1op_call_expression func0op_call_expression "
            "function_call_expression ambiguous_function_call_expression exprCall member_call_expression scoped_call_expression method_call_expression invokation_expression",
    "index": "subscript_expression element_access_expression element_reference index_expression bracket_index_expression subset array_element_expression "
             "indexing_expression exprSubscript element_access array_access subscript",
    "member": "member_expression member_access_expression field_expression navigation_expression selector_expression member_access exprDot dot_index_expression selected_component "
              "field_access attribute scoped_identifier qualified_identifier class_constant_access_expression",
    "choose": "ternary_expression conditional_expression conditional",
    "list": "array array_literal list_literal array_creation_expression collection_literal matrix table_constructor array_expression initializer_list "
            "implicit_array_creation_expression list",
    "name": "this self this_expression self_expression identifier simple_identifier variable_name scalar variable name word bareword varname constant property_identifier field_identifier simple_name "
            "type_identifier command_name",
    "int": "number integer integer_literal number_literal int_literal decimal_integer_literal literalNumber hex_integer_literal hex_literal decimal_literal long_literal hex_literal unsigned_literal",
    "text": "string string_literal interpreted_string_literal string_content encapsed_string line_string_literal literalString character string_value "
            "interpolated_string_literal template_string interpolated_string_expression",
    "true": "true True kTrue TRUE", "false": "false False kFalse FALSE",
    "none": "null nil none null_literal nullptr NULL",
}
ROLE = {t: role for role, names in ROLES.items() for t in names.split()}
OPS = {"+": "+", "-": "-", "*": "*", "/": "/", "%": "%", "<<": "<<", ">>": ">>", "&": "&", "|": "|", "^": "^",
       "==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">=", "&&": "and", "||": "or", "and": "and", "or": "or"}
COMPARES = ("==", "!=", "<", "<=", ">", ">=")
LEVEL = {"or": 1, "and": 2, "|": 3, "^": 4, "&": 5, "==": 6, "!=": 6, "<": 7, "<=": 7, ">": 7, ">=": 7, "<<": 8, ">>": 8, "+": 9, "-": 9, "*": 10, "/": 10, "%": 10, "//": 10}
PUNCTUATION = {"(", ")", "{", "}", ";", ",", "\n", ":", "$", "then", "do", "end", "begin", "fi", "done", "((", "))", "$((", "comma", "of", "\\"}
COMMENTS = ("comment", "line_comment", "block_comment", "multiline_comment", "documentation_comment", "pod", "marginalia", "doc_comment")


class Syntax:
    def __init__(self, profile):
        self.p = profile
        self.role = {**ROLE, **profile.roles}
        self.ops = {**OPS, **profile.ops}

    # ---- helpers
    def kids(self, n):
        """The children that say something: no comments, no punctuation."""
        out = []
        for c in n.children:
            if c.type in COMMENTS or c.is_extra or not c.is_named and (c.type in PUNCTUATION or not c.type.strip()) or c.is_missing or c.type == "comma":
                continue
            out.append(c)
        return out

    def named(self, n):
        return [c for c in self.kids(n) if c.is_named]

    def field(self, n, *names):
        for f in names:
            c = n.child_by_field_name(f)
            if c is not None:
                return c
        return None

    def what(self, n):
        return self.p.role_of(self, n) or self.role.get(n.type)

    def name(self, n):
        """The bare name that a node is, or None: `$x`, `x`, a wrapper around it."""
        for _ in range(40):
            if self.what(n) == "name" or n.type == "variable":
                s = re.sub(r"^[$@%]+\{?|\}$", "", text(n).strip())
                return self.p.fold(s) if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*[?!]?", s) else None
            k = self.kids(n)
            if len(k) != 1:
                return None
            n = k[0]
        return None

    # ---- expressions
    def expr(self, n):
        got = self.p.expression(self, n)
        if got is not None:
            return got
        if (got := maps.expression(self, n)) is not None:
            return got
        if cases.is_one(self, n):
            return cases.value(self, n)
        role, k = self.what(n), self.kids(n)
        if role == "int":
            return self.number(n)
        if role in ("true", "false"):
            return "bool", role == "true", n
        if role == "none":
            return "none", n
        if role == "text":
            return self.string(n)
        if role == "name":
            s = self.name(n)
            if s is None:
                raise Refused(n, f"the name {text(n)[:40]}")
            low = text(n)
            if low in self.p.words:
                return *self.p.words[low], n
            return "var", s, n
        if role == "choose":
            parts = [c for c in k if c.is_named]
            if len(parts) != 3:
                raise Refused(n, f"{n.type}")
            return "if", self.expr(parts[0]), self.expr(parts[1]), self.expr(parts[2]), n
        if role == "if":
            return self.if_value(n)
        if role == "call":
            return self.call(n)
        if role == "index":
            return self.index(n)
        if self.p.regroup and k and n.type in ("navigation_expression", "call_expression") and self.operator(k[0]):
            return self.grouped(n)
        if role == "member":
            return self.member(n)
        if role == "list":
            return "list", tuple(self.expr(c) for c in self.items(n)), n
        if self.operator(n):
            return self.grouped(n)
        if len(k) == 2 and (op := self.p.prefix.get(text(k[0]).strip())):
            if self.operator(k[1]) and not text(k[0]).strip().isalpha() and text(k[0]).strip() != "-not":
                raise Refused(n, f"{short(n)}: put parentheses around what {text(k[0])} belongs to")
            e = self.expr(k[1])
            if op == "-" and e[0] == "int" and (e[1] == 0 or self.p.name in FITS_IN or text(k[1]).strip()[:1].isdigit()):
                return "int", -e[1], n
            return ("un", op, e, n) if op != "+" else e
        if len(k) == 1 and k[0].start_byte >= n.start_byte:
            return self.expr(k[0])
        raise Refused(n, f"{n.type}: {short(n)}")

    def operator(self, n):
        """The operator of `left op right`, or None."""
        k = self.kids(n) if n.children else ()
        if len(k) != 3 or self.what(n) in ("choose", "if", "assign", "decl"):
            return None
        t = text(k[1]).strip()
        return self.ops.get(t.lower() if t[:1].isalpha() or t[:1] in "-." and len(t) > 1 else t)

    def grouped(self, n):
        """`a op b op c`, grouped here by the language's own table and not as the parser did. The two must agree: a wrong reading of
        what belongs together would be a wrong check. Where a parser is known to be wrong (regroup), the table decides."""
        parts = self.spread(n)
        level = self.p.level
        at = [0]

        def climb(least):
            left, shape = parts[at[0]]
            at[0] += 1
            while at[0] < len(parts) and level[parts[at[0]]] >= least:
                op = parts[at[0]]
                at[0] += 1
                right, other = climb(level[op] + (op != "join" or self.p.name != "lua"))     # Lua's .. joins from the right
                if op in COMPARES and left[0] == "bin" and left[1] in COMPARES and left[-1] is n:
                    raise Refused(n, f"{short(n)}: a comparison of a comparison")
                left = (op, left, right, n) if op in ("and", "or") else ("bin", op, left, right, n)
                shape = f"({shape}{op}{other})"
            return left, shape
        e, shape = climb(0)
        if not self.p.regroup and shape != self.shape(n):
            raise Refused(n, f"{short(n)}: put parentheses in it, for it can be read in two ways")
        return e

    def spread(self, n):
        """[(expression, its place as text), op, ...] of all that stands side by side without parentheses."""
        k = self.kids(n) if n.children else ()
        if op := self.operator(n):
            one = lambda c: [(self.expr(c), str(c.start_byte))] if self.bracketed(c) else self.spread(c)
            return [*one(k[0]), op, *one(k[2])]
        if self.p.regroup and k and self.operator(k[0]) and n.type in ("navigation_expression", "call_expression"):
            *front, _ = self.spread(k[0])                      # (a / b).c is really a / b.c
            return [*front, (self.expr(Moved(n, self.last_of(k[0]))), "")]
        if self.what(n) in ("choose", "if"):
            raise Refused(n, f"{short(n)}: put parentheses around it")
        if len(k) == 1 and n.start_byte == k[0].start_byte and n.end_byte == k[0].end_byte and not n.children[0].type.startswith("("):
            return self.spread(k[0])
        return [(self.expr(n), str(n.start_byte))]

    def last_of(self, n):
        while self.operator(n):
            n = self.kids(n)[2]
        return n

    def bracketed(self, n):
        """Do parentheses stand around it as brothers of it, and not as a node of their own?"""
        a, b = n.prev_sibling, n.next_sibling
        return a is not None and b is not None and a.type == "(" and b.type == ")"

    def shape(self, n):
        k = self.kids(n) if n.children else ()
        if op := self.operator(n):
            one = lambda c: str(c.start_byte) if self.bracketed(c) else self.shape(c)
            return f"({one(k[0])}{op}{one(k[2])})"
        if len(k) == 1 and n.start_byte == k[0].start_byte and n.end_byte == k[0].end_byte:
            return self.shape(k[0])
        return str(n.start_byte)

    def number(self, n):
        s = re.sub(r"[_']", "", text(n).strip())
        m = re.fullmatch(self.p.integer, s)
        if not m:
            raise Refused(n, f"the number {s[:30]}: only whole numbers are read")
        s = m[1]
        try:
            return "int", int(s, 0) if re.match(r"-?0[xXbBoO]", s) else int(s) if not re.fullmatch(r"0\d+", s) else self.octal(n, s), n
        except ValueError:
            raise Refused(n, f"the number {s[:30]}") from None

    def octal(self, n, s):
        raise Refused(n, f"the number {s}: it is octal in some languages")

    def string(self, n):
        s = text(n)
        holes = [c for c in walk(n) if c.type in ("interpolation", "template_substitution", "string_interpolation", "simple_expansion", "expansion", "command_substitution", "scalar",
                                                  "variable_name", "line_str_text_expr", "interpolated_expression", "interpolated_identifier", "variable")]
        if not holes:
            return "text", s, n
        parts = []
        for c in holes:
            if any(o is not c and o.start_byte <= c.start_byte and c.end_byte <= o.end_byte and (o.start_byte, o.end_byte) != (c.start_byte, c.end_byte) for o in holes):
                continue                                       # part of another one, and read with it
            if c.type == "interpolated_identifier":            # Kotlin's $name
                parts.append(("var", self.p.fold(text(c)), c))
                continue
            k = [x for x in self.named(c) if x.type != "interpolation_brace"]
            # only `{value}` alone: a format such as {x:02d} can fail by itself, and a bare $name has other rules in each shell
            if c.type not in ("interpolation", "template_substitution", "string_interpolation", "interpolated_expression") or len(k) != 1:
                raise Refused(n, "a text with values put into it")
            parts.append(self.expr(k[0]))
        return "format", tuple(parts), n

    def items(self, n):
        k = self.named(n)
        while len(k) == 1 and k[0].type in ("list_elements", "row", "initializer_expression", "array_initializer", "expression_list", "argument_list", "arguments", "literal_value"):
            k = self.named(k[0])
        return k

    def if_value(self, n):
        c, then, other = self.if_parts(n)
        one = lambda b: self.expr(b[0]) if len(b) == 1 else None
        a, b = one(then), one(other)
        if a is None or b is None:
            raise Refused(n, "an if that gives a value, and whose branches are more than one expression")
        return "if", self.expr(c), a, b, n

    def callee(self, n):
        """(receiver node or None, name, argument nodes) of a call."""
        got = self.p.callee(self, n)
        if got is not None:
            return got
        args = self.field(n, "arguments", "args", "argument_list")
        f, recv = self.field(n, "function", "method", "name", "entity"), self.field(n, "receiver", "object", "scope")
        rest = [c for c in self.kids(n) if c.is_named or c.type.strip().isalpha()]
        if f is None and rest:
            f = rest[0]
        if args is None:
            args = next((c for c in rest if c is not f and "arg" in c.type.lower() or c.type == "call_suffix"), None)
        if f is None:
            raise Refused(n, f"the call {short(n)}")
        many = []
        if args is not None:
            many = self.named(args)
            while len(many) == 1 and many[0].type in ("value_arguments", "argument_list", "arguments", "argument_expression_list"):
                many = self.named(many[0])
        elif len(rest) > 1 and self.field(n, "function") is not None:
            many = [c for c in rest if c.start_byte > f.start_byte]
        if recv is None and self.what(f) == "member":
            k = [c for c in self.kids(f) if c.is_named]
            recv, f = k[0], k[-1]
        return recv, text(f).strip().lstrip(".").lstrip(":"), many

    def call(self, n):
        recv, name, args = self.callee(n)
        if re.search(r"[({\[]", name):
            raise Refused(n, f"the call {short(n)}")
        name = self.p.fold(name)
        args = [self.unwrap(a) for a in args]
        if recv is not None:
            whole = f"{text(recv)}.{name}".replace("::", ".").replace("->", ".").replace("[", "").replace("]", "")
            if whole in self.p.known:
                return "call", whole, tuple(self.expr(a) for a in args), n
            return "method", self.expr(recv), name, tuple(self.expr(a) for a in args), n
        return "call", name, tuple(self.expr(a) for a in args), n

    def unwrap(self, a):
        """An argument without its label; a named argument is refused, for the order is what is checked."""
        if a.type in ("argument", "value_argument", "simple_argument") and any(c.type in ("=", ":", "label") or c.type == "value_argument_label" for c in a.children):
            raise Refused(a, f"the named argument {short(a)}")
        return a

    def index(self, n):
        a = self.field(n, "object", "expression", "argument", "operand", "array", "table", "function", "value", "entity")
        k = self.named(n)
        a = a if a is not None else k[0]
        i = [c for c in k if c.start_byte >= a.end_byte]
        while len(i) == 1 and i[0].type in ("bracketed_argument_list", "arguments", "indexing_suffix", "exprArgs", "subscript_argument_list", "argument_list", "argument"):
            i = self.named(i[0])
        if len(i) != 1:
            raise Refused(n, f"{short(n)}: only one index is read")
        return "index", self.expr(a), self.expr(i[0]), n

    def member(self, n):
        k = [c for c in self.kids(n) if (c.is_named or c.type == "this") and c.type != "kDot"]      # Pascal names its dot; C#'s `this` has no name
        if len(k) != 2:
            raise Refused(n, f"{short(n)}")
        whole = text(n).replace("::", ".").replace(" ", "")
        if whole in self.p.known:
            return "call", whole, (), n
        return "method", self.expr(k[0]), self.p.fold(re.sub(r"^\W+", "", text(k[1]))), (), n

    # ---- statements
    def block(self, n):
        out = []
        short_body = n.type == "arrow_expression_clause" or n.parent is not None and n.parent.type == "arrow_function" and n.type != "statement_block" and n.parent.child_by_field_name("body") == n
        if short_body:                                         # (a, b) => a * b
            e = n if n.type != "arrow_expression_clause" else self.named(n)[-1]
            return [("return", self.expr(e), e)]
        if n.children and n.children[0].type == "=":           # fun f(x: Int): Int = x + 1
            e = self.named(n)[-1]
            return [("return", self.expr(e), e)]
        for c in ([n] if self.what(n) not in ("block",) else self.kids(n)):
            out += self.stmt(c)
        return out

    def body(self, parts):
        out = []
        for c in parts:
            out += self.block(c)
        return out

    def stmt(self, n):
        if cases.is_one(self, n):
            return cases.statement(self, n)
        got = self.p.statement(self, n)
        if got is not None:
            return got
        if n.type == "pass_statement":
            return []
        if n.type in ("try_statement", "try_expression", "begin", "try") and n.child_count > 1:
            return self.caught(n)
        role, k = self.what(n), self.kids(n)
        if role == "block":
            return self.block(n)
        if role == "if":
            c, then, other = self.if_parts(n)
            return [("if", self.expr(c), self.body(then), self.body(other), n)]
        if role == "while":
            c = self.field(n, "condition") or self.named(n)[0]
            rest = [x for x in self.named(n) if x.start_byte >= c.end_byte]
            return [("while", self.expr(c), self.body(rest), [], n)]
        if role == "for":
            return self.loop(n)
        if role == "return":
            word = text(k[0]).lower() if k else ""
            if word in ("break", "continue"):
                return [(word, n)]
            if word == "throw":
                return [("stop", n)]
            rest = [c for c in k if text(c).lower() != "return"]
            while len(rest) == 1 and rest[0].type in ("expression_list", "argument_list"):
                rest = self.kids(rest[0])
            if len(rest) > 1:
                raise Refused(n, "more than one result")
            return [("return", self.expr(rest[0]) if rest else None, n)]
        if role in ("break", "continue"):
            if len([c for c in k if c.is_named]) and role == "break" and text(n).strip(" ;\n").lower() not in ("break", "last", "next"):
                raise Refused(n, short(n))
            return [("continue" if text(n).strip().lower() == "next" else role, n)]
        if role == "stop":
            return [("stop", n)]
        if role in ("decl", "assign", "count") or len(k) == 3 and text(k[1]).strip() in self.p.assigns:
            return self.assign(n)
        if role == "expr" and len(k) == 1 and text(k[0]) != text(n).strip(" \n;") or role == "expr" and len(k) == 1:
            return self.stmt(k[0])
        if role in ("call", "method"):
            return self.effect(n)
        if role is None and len(k) == 1 and k[0].is_named:
            return self.stmt(k[0])
        if role is None and not k:
            return []
        return [("do", self.expr(n), n)]

    HANDLERS = ("catch_clause", "except_clause", "catch_block", "rescue")

    def caught(self, n):
        """try and catch: ("try", body, handler, ..., n). A handler begins with the names that stand before its block."""
        body, handlers, k = None, [], []
        for c in self.kids(n):
            k += self.kids(c) if c.type == "catch_clauses" else [c]
        k = [c for c in k if c.type.lower().lstrip("k") not in ("try", "begin", "end")]
        if n.type == "begin":                                  # Ruby: the statements stand in it without a block
            at = next((i for i, c in enumerate(k) if c.type in ("rescue", "ensure", "else")), len(k))
            body, k = k[:at], k[at:]
        while k:
            c = k.pop(0)
            if self.what(c) == "block" and body is None and not handlers:
                body = c
                continue
            if c.type not in self.HANDLERS:
                raise Refused(c, f"`{short(c)}`: of an error that is caught, only try and catch are read")
            inner = self.kids(c)
            blocks = [x for x in inner if self.what(x) == "block"]
            if not blocks and k and self.what(k[0]) == "block":        # Dart: the block stands beside it
                blocks = [k.pop(0)]
            if len(blocks) > 1 or any(x.type in ("catch_filter_clause", "case_block") for x in inner):
                raise Refused(c, f"`{short(c)}`: this way of catching is not read")
            names = {self.p.fold(text(x).lstrip("$")) for y in inner if y not in blocks for x in walk(y) if not x.children and re.fullmatch(r"\$?[A-Za-z_]\w*", text(x))}
            handlers.append([("caught", tuple(sorted(names)), c), *(self.block(blocks[0]) if blocks else [])])
        if not handlers:
            raise Refused(n, "a try that catches nothing")
        return [("try", self.body(body if isinstance(body, list) else [body] if body is not None else []), *handlers, n)]

    def effect(self, n):
        """A call that stands alone."""
        recv, name, args = self.callee(n)
        whole = f"{text(recv)}.{name}" if recv is not None else name
        if name in self.p.stops or whole in self.p.stops:
            return [("stop", n)]
        if name in self.p.returns and len(args) < 2:
            return [("return", self.expr(self.unwrap(args[0])) if args else None, n)]
        if name in self.p.pushes and (recv is not None and len(args) == 1 or recv is None and len(args) == 2):
            xs, item = (recv, args[0]) if recv is not None else args
            return [("push", self.expr(xs), self.expr(self.unwrap(item)), n)]
        return [("do", self.expr(n), n)]

    def if_parts(self, n):
        """(condition node, nodes of the branch, nodes of the other branch)."""
        c = self.field(n, "condition")
        a, b = self.field(n, "consequence"), self.field(n, "alternative")
        if c is not None and c.is_named and a is not None and b is not None and self.what(b) != "else" and self.what(b) != "if" and "clause" not in b.type:
            return c, [a], [b]
        k = [x for x in self.kids(n) if x.is_named]
        if c is None or not c.is_named:
            c = k[0]
        before = [x for x in k if x.end_byte <= c.start_byte]
        after = [x for x in self.kids(n) if x.start_byte >= c.end_byte]
        then, other, seen = [], [], False
        for i, x in enumerate(after):
            if not x.is_named:
                seen = seen or x.type.lower() == "else"
            elif self.what(x) == "else" or x.type in ("else_if_clause", "elif_clause", "elseif_clause", "elsif", "elseif_statement", "else_clauses", "elseif_clauses", "nested_if_else"):
                other += self.others(after[i:])
                return c, before + then, other
            elif seen:
                other.append(x)
            else:
                then.append(x)
        return c, before + then, other

    def others(self, clauses):
        """else and `else if` clauses, the second holding the ones after it."""
        x = clauses[0]
        if self.what(x) == "else":
            return [c for c in self.kids(x) if c.is_named]
        return [Chain(x, clauses[1:])]

    def loop(self, n):
        k = [c for c in self.kids(n)]
        texts = [text(c) for c in k]
        body = self.field(n, "body", "block")
        # for (init; test; step)
        head = next((c for c in k if c.type in ("for_clause", "for_loop_parts")), n)
        semis = [c for c in head.children if c.type == ";"]
        test = self.field(head, "condition", "test", "for_condition")
        if semis and test is not None:
            first = self.field(head, "initializer", "init", "initialize", "initialiser", "for_initializer")
            step = self.field(head, "update", "increment", "iterator", "for_iterator")
            body = body if body is not None else self.named(n)[-1]
            if test.type == ";" or first is None or first.type == ";" or step is None:
                raise Refused(n, "a for without a start, a test or a step")
            return [*self.stmt(first), ("while", self.expr(test), self.block(body), self.stmt(step), n)]
        # for x in a..b, for x in xs
        if self.p.name in ("javascript", "typescript"):
            of = any(c.type == "of" for c in n.children)
            if not of or "await" in texts:
                raise Refused(n, "for ... in runs over the keys, as texts: write for ... of for the items" if "in" in texts else f"the loop {short(n)}")
        if "in" in texts or self.p.name in ("javascript", "typescript") or any(c.type in ("foreach_statement", "for_range_loop", "enhanced_for_statement") for c in (n,)) or "=" in texts:
            named = [c for c in k if c.is_named]
            body = body if body is not None else named[-1]
            head = [c for c in named if c.end_byte <= body.start_byte and self.p.keeps(c)]
            if len(head) < 2:
                raise Refused(n, f"the loop {short(n)}")
            who, seq = self.name(head[-2]), head[-1]
            if who is None and len(self.named(head[-2])) > 1:
                who = self.name(self.named(head[-2])[-1])
            if who is None:
                raise Refused(n, f"the loop {short(n)}")
            return [self.over(who, seq, self.block(body), n)]
        raise Refused(n, f"the loop {short(n)}")

    def over(self, who, seq, body, n):
        r = self.p.range_of(self, seq)
        if r is not None:
            low, high, inside = r
            return "range", who, low, high, inside, body, n
        return "each", who, self.expr(seq), body, n

    def assign(self, n):
        k = self.kids(n)
        if self.what(n) == "count" or len(k) == 2 and any(text(c) in ("++", "--") for c in k):
            op = next((text(c) for c in k if text(c) in ("++", "--")), None)
            who = next((c for c in k if c.is_named and text(c) not in ("++", "--")), None)
            if op is None or who is None:
                return [("do", self.expr(k[0]), n)] if len(k) == 1 else self.no(n)
            return [("aug", self.expr(who), op[0], ("int", 1, n), n)]
        i = next((i for i, c in enumerate(k) if text(c).strip() in self.p.assigns), None)
        if i is None:
            inner = [c for c in k if self.what(c) in ("decl", "assign")]
            if inner:
                return [s for c in inner for s in self.assign(c)]
            if self.what(n) == "decl":                          # declared, and not set yet: a read before it is set is found
                return []
            return self.no(n)
        op, left, right = text(k[i]).strip(), k[:i], k[i + 1:]
        left = [c for c in left if c.is_named and self.what(c) not in ("block",)]
        if not left or len([c for c in right if c.is_named]) != 1:
            return self.no(n)
        right = next(c for c in right if c.is_named)
        while right.type in ("expression_list", "pipeline") and len(self.named(right)) == 1:
            right = self.named(right)[0]
        target = self.field(n, "left", "name", "pattern", "target", "lhs", "declarator")
        target = target if target is not None and target.end_byte <= k[i].start_byte else left[-1]
        who = self.name(target)
        left_ = ("var", who, target) if who else self.expr(target)
        if left_[0] not in ("var", "index"):
            raise Refused(target, f"a store into {short(target)}")
        kind = self.p.assigns[op]
        if kind == "=":
            return [("set", left_, self.expr(right), self.p.declared(self, n) if self.what(n) == "decl" else None, n)]
        return [("aug", left_, self.ops.get(kind, kind), self.expr(right), n)]

    def no(self, n):
        raise Refused(n, f"{n.type}: {short(n)}")


class Moved:
    """A postfix node with another first child."""
    is_named, is_extra, is_missing = True, False, False

    def __init__(self, n, first):
        i = next(i for i, c in enumerate(n.children) if c.is_named)
        self.children = [first, *n.children[i + 1:]]
        self.type, self.parent = n.type, n.parent
        self.start_byte, self.end_byte, self.start_point, self.end_point = first.start_byte, n.end_byte, first.start_point, n.end_point
        self.text = n.text[first.start_byte - n.start_byte:]

    def child_by_field_name(self, f):
        return None


class Chain:
    """An `else if` clause, seen as an if whose else is what comes after it."""
    is_named, type, is_extra, is_missing, parent = True, "if_statement", False, False, None

    def __init__(self, n, rest):
        self.n, self.rest = n, rest
        self.children = [*n.children, *rest]
        self.start_byte, self.end_byte, self.start_point, self.end_point, self.text = n.start_byte, n.end_byte, n.start_point, n.end_point, n.text

    def child_by_field_name(self, f):
        return self.n.child_by_field_name(f)


def short(n):
    s = " ".join(text(n).split())
    return s if len(s) <= 50 else s[:47] + "..."


def walk(n):
    yield n
    for c in n.children:
        yield from walk(c)


from . import cases, maps  # noqa: E402  (it needs the names above)
