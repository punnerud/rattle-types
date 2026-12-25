"""The classes of assumption, and the three grades of a result by what it rests on. DESIGN.md sections 9.1 and 11.5.

A result lists every assumption that it rests on, as (class, text). The classes fall into three grades:

  none      no assumption: the result rests on the trusted parts alone
  declared  only what somebody wrote down, or what the project shows: a written annotation (`declared`), a claim of a
            library stub (`stub`), and the stated assumptions of milestones A and B (`name`, `self`, `closed`,
            `library`, `boundary`). A declaration is a CLAIM, not a proof: Python does not enforce an annotation, and
            a stub describes a library from outside
  guessed   at least one assumption that nobody wrote: a kind guessed from a value's use, operators on values of
            unknown type, a length that unknown code is assumed to leave alone, two arguments assumed to differ, a
            suggestion that is an assumption (`suggested`: a type proposed by a person or a model)

`written` is the narrower grade inside `declared`: only annotations and stubs, none of the stated assumptions.

`checked` (DESIGN.md section 11.6) is a declared type that the project's own code was proved to meet: a parameter's
type at every call of the function that the project shows, when it shows them all, or a result's type at every return.
It is still in the grade `declared`, and never in `none`: code outside the project can call the function with anything,
and that the project shows every call is itself a stated assumption. `standing` tells the two apart: a result rests on
`checked` declarations only, or on at least one that nothing checked (`declared`).
"""
WRITTEN = frozenset({"declared", "stub"})
CHECKED = frozenset({"checked"})
STATED = frozenset({"name", "self", "closed", "library", "boundary"})
GUESSED = frozenset({"guess", "method", "test", "operators", "fixed", "alias", "suggested"})
TEXT = {"declared": "a declared type is true", "stub": "a library stub says what the library does",
        "guess": "a value has a kind that its use suggests", "method": "a method name means a builtin kind",
        "test": "a test says what kind a value has", "fixed": "unknown code does not change a length",
        "operators": "operators of unknown values run no code that matters", "alias": "two arguments are not the same object",
        "name": "a module-level name is not rebound", "self": "a method's receiver is an instance of its class",
        "closed": "the project shows every place that sets an attribute, changes a map or replaces a method",
        "library": "another library runs as its source reads", "boundary": "a result is checked at run time",
        "suggested": "a suggested type is true",
        "checked": "a declared type holds wherever the project's own code gives the value: proved at each call or return"}


def grade(assumes):
    """none, declared or guessed, for the (class, text) pairs or the classes that a result rests on. A class that
    this module does not know counts as guessed: a new kind of assumption is never taken for a declaration."""
    classes = {a if isinstance(a, str) else a[0] for a in assumes}
    if not classes:
        return "none"
    return "declared" if classes <= WRITTEN | STATED | CHECKED else "guessed"


def standing(assumes):
    """The grade, with `declared` told apart: `checked` if no declaration that it rests on is a bare claim (each was
    proved at the calls or returns that the project shows) and at least one is of that kind; else as `grade`."""
    classes = {a if isinstance(a, str) else a[0] for a in assumes}
    g = grade(classes)
    return "checked" if g == "declared" and classes & CHECKED and not classes & WRITTEN else g


def written(assumes):
    """Only annotations and stubs (and at least one of them)."""
    classes = {a if isinstance(a, str) else a[0] for a in assumes}
    return bool(classes) and classes <= WRITTEN
