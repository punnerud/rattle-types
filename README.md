# rattle-python

Rattle-style types for ordinary Python functions, checked by [AnTT](https://github.com/punnerud/rattle), Rattle's
proof checker. The goal is to give **many** Python functions types such as `0 <= i < len(xs)`, prove them
automatically where possible, and recheck only what changed. Porting single functions to Rattle comes second.

> **Status: groundwork. Nothing is proved about your Python code yet.** The reversible front end, the model of a
> Python subset, the recheck index and the lock file work and are tested. The type layer is designed, not built.

## What works

| Part | State |
|---|---|
| Python to a small core AST and back, byte for byte (`pyport/front.py`, `layout.py`) | tested |
| Evaluator for the core, compared with CPython (`pyport/evaluate.py`) | tested |
| The same core and evaluator in AnTT (`antt/`) | AnTT admits it all; it reproduces CPython's answers on 231 runs |
| Hashes per function, and a lock file that plain Python can check (`pyport/index.py`, `lock.py`) | tested, within one file |
| Survey of the standard library (`survey/`) | measured |
| Types, whole call subtrees, dependencies across files | designed in [DESIGN.md](DESIGN.md), or planned |

The subset is small: int, bool, bytes and flat lists, with annotations. Everything else is rejected with a place and a
reason. Of the 16,266 functions in Python's standard library, 2 fit it whole. So the type layer will not reject a
function for one unsupported line: it treats that line as unknown and checks the rest.

## Try it

Python 3.12 or later, standard library only. The scripts run at low priority on a Mac.

```sh
./run_tests.sh             # all checks, about a minute
./run_tests.sh --faults    # planted faults that the checks must catch, about two minutes
python3 -m pyport.lock write my.lock samples/*.py
python3 -m pyport.lock check my.lock      # what changed since, and why; never runs the checked code
python3 survey/survey.py
antt/check.sh --no-cache   # needs a built checkout of Rattle in ../rattle, or ANTT=/path/to/antt
```

A matching lock file says that the code is unchanged. It does not say that anything was proved.

## Next

1. Lemmas so that Python's `//` is proved automatically.
2. A checking translation in which unsupported code becomes an explicit unknown.
3. Obligations read from the code itself (division, indexing, shifts): prove, refute or move to the caller.
4. Types for `self` and attributes, which the survey shows matter most.
5. Dependencies across files and imports, with Python and Rattle functions in the same tree, and one verdict for a whole
   module or package.

## Growing on demand

Not everything has to be supported from the start. Unsupported code is an explicit unknown, and the report ranks the
unknowns by how many functions they block. An LLM can then add one piece at a time. What it takes to accept a piece
depends on whether AnTT can catch a mistake in it:

| Piece | A mistake is caught by | Accepted when |
|---|---|---|
| a type for a function, a loop invariant, a lemma | AnTT, which checks the proof | AnTT accepts it; a person still judges whether the type says what was meant |
| a type for a builtin, a C function or a library | tests only: it is an axiom | it agrees with CPython on generated and edge inputs, and a person approves it |
| a new language construct (translation and model) | tests only: it defines what Python means | the same, and planted faults in the new rule are caught |

This is a plan. Today new pieces are added by hand.

## Licence

Apache-2.0, see [LICENSE](LICENSE).
