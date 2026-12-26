"""switch, match, when, case and select of any language, read as a chain of ifs. Nothing else in the checker knows of them.

    a head      what stands before the `:`, `->` or `=>` of a branch: numbers, texts, true and false, ranges, or the word for all the rest
    a branch    may end with a break where the language needs one. One that runs on into the next is refused, and so is a break in the
                middle of a branch, a name that takes the value, and a test on a branch.
"""
import re

from .syntax import COMMENTS, Refused, short, text

WHOLE = set("switch_expression switch_statement match_expression match_statement match_block_expression expression_switch_statement when_expression case_statement "
            "case select_case_statement SwitchExpr".split())
INNER = set("switch_block switch_body compound_statement match_block block case_block switch_clauses".split())
BRANCH = set("switch_block_statement_group switch_rule case_statement switch_section switch_expression_arm switch_case switch_default switch_statement_case "
             "switch_statement_default default_statement match_conditional_expression match_default_expression expression_case default_case switch_entry when_entry "
             "match_arm case_clause when else caseCase case_statement_alternative SwitchProng switch_clause otherwise_clause".split())
ENDS = {":", "->", "=>"}
HEAD = set("pattern case_value_range_list default switch_clause_condition caseLabel".split())        # where no sign ends the head
WORDS = {"case", "when", "switch", "match", "select", "is", "of", "in", "end", "esac", "kcase", "kof", "kend", "case_builtin", "then", "end_select_statement"}
REST = {"default", "else", "_", "others", "otherwise"}
OR = {",", "|", "or", "\n", "comma", "{", "}"}
# The sign of a range -> does the last number belong to it?
RANGES = {"rust": {"..=": True, "..": False}, "swift": {"...": True, "..<": False}, "kotlin": {"..": True, "..<": False}, "ada": {"..": True}, "pascal": {"..": True},
          "ruby": {"..": True, "...": False}, "zig": {"...": True}, "fortran": {":": True}, "c": {"...": True}, "cpp": {"...": True}, "objc": {"...": True}}
LEAVES_SWITCH = "c cpp objc java javascript typescript csharp php dart go swift powershell".split()      # what `break` leaves there; elsewhere the loop around it
RUNS_ON = "c cpp objc java javascript typescript csharp php dart".split()                                 # an empty branch shares the next one
FAILS = "rust swift zig ada scala".split()                         # no branch for a value: no program, or an error when it runs
FAILS_AS_VALUE = "java csharp kotlin php dart".split()


def is_one(s, n):
    if n.type not in WHOLE or not n.child_count or n.type == "case_statement" and n.child(0).type != "case":
        return False
    return s.p.name not in ("sql", "mysql", "sqlite", "plpgsql", "cobol") and not (n.type in BRANCH and n.parent is not None and n.parent.type in WHOLE | INNER and branches(n)[1] == [])


def branches(n):
    """(the nodes of what is looked at, [(head nodes, body nodes, is it the rest, node)])."""
    subject, out, todo = [], [], list(n.children)
    while todo:
        c = todo.pop(0)
        low = text(c).strip().lower()
        if c.type in COMMENTS or c.is_extra or c.type.lower() in WORDS and c.type != "when" or c.type in ("(", ")", "{", "}", ";", "\n", ",") or not low:
            continue
        if c.type in INNER and not out:
            todo = list(c.children) + todo
        elif c.type == "kElse" or c.type == "else" and not c.child_count:
            out.append(([], [x for x in todo if x.is_named and x.type != "kEnd" and x.type not in COMMENTS], True, c))
            break
        elif c.type in BRANCH and c.child_count:
            out.append(branch(c))
        elif out:
            raise Refused(c, f"`{short(c)}` between the branches")
        else:
            subject.append(c)
    return [c for c in subject if c.is_named], out


def branch(c):
    k = [x for x in c.children if x.type not in COMMENTS and not x.is_extra]
    at = next((i for i, x in enumerate(k) if x.type in ENDS), None)
    if at is not None:
        head, body = k[:at], k[at + 1:]
    else:
        last = max((i for i, x in enumerate(k) if x.type in HEAD), default=None)
        if last is None and c.type not in ("else", "otherwise_clause"):
            if len(k) < 2 or not k[1].is_named or c.type != "case_clause":
                raise Refused(c, f"the branch {short(c)}")
            last = 1                                                                     # MATLAB: case 1
        head, body = (k[:last + 1], k[last + 1:]) if last is not None else ([], k[1:])
    rest = c.type in ("else", "otherwise_clause")
    return [x for x in head if x.type.lower() not in WORDS], [x for x in body if x.is_named or x.type.isalpha() and x.type not in ("then", "end")], rest, c


def labels(s, n, plain):
    """What a head names: ("one", e), ("range", low, high, is high in it) or ("rest",). plain: they are tests of their own."""
    kids = [c for c in n.children if c.type not in COMMENTS]
    signs = [c.type for c in kids if not c.is_named and c.type.strip()]
    named = [c for c in kids if c.is_named]
    word = text(n).strip().lower()
    if word in REST:
        return [("rest",)]
    if re.fullmatch(r"-\s*\d+", word):
        return [("one", ("int", -int(word[1:]), n))]
    ranges = RANGES.get(s.p.name, {})
    if n.type == "expression_list" or n.type in LISTS and all(x in OR or x.lower() in WORDS or x.lower() in REST or x == ":" and c_label(n) for x in signs):
        out = []
        for c in kids:
            if c.type.lower() in REST or c.is_named:
                out += labels(s, c, plain)
        if out:
            return out
    if plain:
        return [("one", s.expr(n))]
    middle = [c for c in walk_range(n) if text(c).strip() in ranges]
    if middle:
        sign = middle[0]
        ends = [c for c in sign.parent.children if c.is_named and c.id != sign.id and c.type not in ("range_operator",)]
        if len(ends) == 2 and text(n).strip() in (text(sign.parent).strip(), "in " + text(sign.parent).strip()):
            low, high = s.expr(ends[0]), s.expr(ends[1])
            if low[0] == high[0] == "int":
                return [("range", low, high, ranges[text(sign).strip()])]
        raise Refused(n, f"the range {short(n)}")
    if len(named) == 1 and not signs and n.type not in ("identifier", "simple_identifier"):
        return labels(s, named[0], plain)
    e = s.expr(n)
    if e[0] not in ("int", "bool", "text"):
        raise Refused(n, f"the branch for {short(n)}: only numbers, texts, true and false are read there")
    if e[0] == "text" and s.p.name in ("powershell", "php", "matlab"):
        raise Refused(n, f"the branch for the text {short(n)}: {s.p.title} compares it in its own way")
    return [("one", e)]


LISTS = set("switch_label or_pattern union_pattern alternative_pattern match_condition_list discrete_choice_list case_value_range_list SwitchCase caseLabel switch_clause_condition "
            "switch_pattern pattern match_pattern case_pattern when_condition constant_pattern discrete_choice SwitchItem cell row".split())


def c_label(n):
    return n.type in ("caseLabel", "switch_label")


def walk_range(n):
    todo = [n]
    while todo:
        c = todo.pop(0)
        yield c
        todo += c.children


def leaves(body):
    """Does it end with going somewhere else?"""
    if not body:
        return False
    x = body[-1]
    return x[0] in ("return", "break", "continue", "stop") or x[0] == "if" and leaves(x[2]) and leaves(x[3])


def inner(body, word):
    """Is there such a word in it that means the switch, not a loop inside it?"""
    for x in body:
        if x[0] == word or x[0] == "if" and (inner(x[2], word) or inner(x[3], word)) or x[0] == "try" and any(inner(b, word) for b in x[1:-1]):
            return True
    return False


def pure(e, known=()):
    return e[0] in ("var", "int", "bool") or e[0] == "call" and e[1] in known and all(pure(x, known) for x in e[2]) or e[0] == "bin" and pure(e[2], known) and pure(e[3], known) or e[0] == "un" and pure(e[2], known)


def parts(s, n):
    """(the test and the body nodes of each branch in order, the body nodes of the rest or None)."""
    if n.has_error and s.p.name == "kotlin":
        raise Refused(n, "the parser takes `in` or `-` at the start of a branch for a part of the branch before it: put { } around that one's value")
    subject, found = branches(n)
    if len(subject) > 1 or not found:
        raise Refused(n, f"{short(n)}")
    e = s.expr(subject[0]) if subject else None
    if e is not None and not pure(e, s.p.known):
        raise Refused(subject[0], f"{short(subject[0])}: put it in a variable before it is compared")
    if e is None and s.p.name not in ("go", "kotlin", "ruby"):
        raise Refused(n, f"{short(n)}")
    out, rest, waiting, seen, wait_rest = [], None, [], set(), False
    for head, body, is_rest, c in found:
        if s.p.name == "shell":
            raise Refused(c, "case compares texts, and 01 is not 1 there: write if and -eq")
        got = [x for h in head if h.is_named or text(h).strip().lower() in REST for x in labels(s, h, e is None)]
        if not got and not is_rest and c.type not in DEFAULTS:
            raise Refused(c, f"the branch {short(c)}")
        wait_rest = wait_rest or is_rest or c.type in DEFAULTS or ("rest",) in got
        for x in got:
            if x[0] == "one" and e is not None:
                key = (x[1][0], x[1][1])
                if key in seen:
                    raise Refused(c, f"two branches for {short(c)}")
                seen.add(key)
        waiting += [x for x in got if x[0] != "rest"]
        if not body and s.p.name in RUNS_ON and c is not found[-1][3]:
            continue
        if wait_rest:
            if rest is not None:
                raise Refused(c, "two branches for the rest")
            rest = body
        else:
            out.append((test(e, waiting, c), body, c))
        waiting, wait_rest = [], False
    return out, rest


DEFAULTS = ("switch_default", "default_statement", "switch_statement_default", "match_default_expression", "default_case")


def test(e, heads, n):
    got = None
    for x in heads:
        one = x[1] if e is None else ("bin", "==", e, x[1], n) if x[0] == "one" else ("and", ("bin", ">=", e, x[1], n), ("bin", "<=" if x[3] else "<", e, x[2], n), n)
        got = one if got is None else ("or", got, one, n)
    return got


def statement(s, n):
    out, rest = parts(s, n)
    end = [] if rest is not None or s.p.name not in FAILS and not (s.p.name == "php" and n.type == "match_expression") else [("stop", n)]
    if rest is not None:
        end = body_of(s, rest, n, True)
    last = out[-1][2] if out else None
    for c, body, at in reversed(out):
        end = [("if", c, body_of(s, body, at, at is last and rest is None), end, n)]
    return end


def body_of(s, nodes, at, last):
    for x in nodes:
        for c in walk_range(x):
            if c.type in ("fallthrough_statement", "yield_statement", "fallthrough") or text(c).strip() == "fallthrough":
                raise Refused(c, f"`{short(c)}` in a branch")
    out = s.body(nodes)
    name = s.p.name
    if name not in LEAVES_SWITCH:
        return out
    if name in RUNS_ON and not leaves(out) and not last and at.type not in ("switch_rule", "switch_expression_arm", "match_conditional_expression", "match_default_expression"):
        raise Refused(at, f"the branch {short(at)} runs on into the next one: end it with break or return")
    if out and out[-1][0] == "break":
        out = out[:-1]
    if inner(out, "break"):
        raise Refused(at, f"a break in the middle of the branch {short(at)}")
    if name in ("php", "powershell") and inner(out, "continue"):
        raise Refused(at, f"continue in the branch {short(at)}: in {s.p.title} it does not go on with the loop")
    return out


def value(s, n):
    out, rest = parts(s, n)
    if rest is None:
        raise Refused(n, f"{short(n)} gives a value, and has no branch for the rest")

    def one(nodes):
        while len(nodes) == 1 and nodes[0].type in ("expression_statement", "block", "case_block", "control_structure_body", "then", "statements") and len(s.kids(nodes[0])) == 1:
            nodes = s.kids(nodes[0])
        if len(nodes) != 1:
            raise Refused(n, "a branch that gives a value, and is more than one expression")
        return s.expr(nodes[0])
    end = one(rest)
    for c, body, _ in reversed(out):
        end = ("if", c, one(body), end, n)
    return end
