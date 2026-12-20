# rattle-types

A type system on a shared core tree, with Python as the first language adapter (`pyport/`; the language-neutral part
is `shared/`). Rattle-style types for ordinary Python functions, checked by [AnTT](https://github.com/punnerud/rattle), Rattle's
proof checker. The goal is to give **many** Python functions types such as `0 <= i < len(xs)`, prove them
automatically where possible, and recheck only what changed. Porting single functions to Rattle comes second.

> **Status: first obligations proved.** For division, indexing and shifts in ordinary code, AnTT proves 25% of the
> obligations that are not trivial, on a fixed random sample of the standard library. Almost all of these rest on
> stated assumptions about types. Written types, and types for objects, are designed, not built.

## What works

| Part | State |
|---|---|
| Python to a small core AST and back, byte for byte (`pyport/front.py`, `layout.py`) | tested |
| Evaluator for the core, compared with CPython (`pyport/evaluate.py`) | tested |
| The same core and evaluator in AnTT (`antt/`) | AnTT admits it all; it reproduces CPython's answers on 231 runs |
| Hashes per function, and a lock file that plain Python can check (`pyport/index.py`, `lock.py`) | tested, within one file; records what AnTT accepted |
| Checking path for any function: what it can't read becomes an explicit unknown (`pyport/loose.py`, `shared/`) | tested against CPython, with planted faults |
| Obligations for `//`, `%`, `/`, indexing and shifts, each proved, refuted, moved to the caller, or unknown | measured: [survey/SAMPLE.txt](survey/SAMPLE.txt) |
| Lemmas for Python's `//` and `%` on Rattle's integers (`antt/src/Floor.antt`) | AnTT admits them |
| Survey of the standard library (`survey/`) | measured |
| Written types, types for objects, whole call subtrees, dependencies across files | designed in [DESIGN.md](DESIGN.md), or planned |

The subset is small: int, bool, bytes and flat lists, with annotations. Everything else is rejected with a place and a
reason. Of the 16,266 functions in Python's standard library, 2 fit it whole. So the checking path does not reject a
function for one unsupported line: it treats that line as unknown and checks the rest.

On the fixed sample of 300 library functions (816 obligations):

| | Proved | Moved to the caller | Refuted | Unknown |
|---|---|---|---|---|
| all | 281 | 26 | 0 | 509 |
| without the 105 that a trivial check settles | 176 (24.8%), 13 with no assumption | 26 | 0 | 509 (71.6%) |

Median 0.32 s per function, 95th percentile 1.7 s, proofs checked by AnTT included.

## Try it

Python 3.12 or later, standard library only. The scripts run at low priority on a Mac.

```sh
./run_tests.sh             # all checks, about a minute
./run_tests.sh --faults    # planted faults that the checks must catch, about two minutes
./run_tests.sh --loose     # the checking path; with --faults, its planted faults
python3 -m pyport.lock write my.lock samples/*.py
python3 -m pyport.lock prove my.lock samples/*.py      # needs AnTT; the results of each obligation
python3 -m pyport.lock check my.lock      # what changed since, and why; never runs the checked code
python3 survey/survey.py
python3 survey/measure.py  # needs AnTT: the fixed sample of 300 library functions; it goes on where it stopped
antt/check.sh --no-cache   # needs a built checkout of Rattle in ../rattle, or ANTT=/path/to/antt
```

A matching lock file says that the code and its obligations are unchanged. It does not show that AnTT ever accepted
them: whoever can edit the file can write `proved`.

## Next

1. Dependencies across files and imports, with Python and Rattle functions in the same tree, and one verdict for a whole
   module or package. A module is reduced to its gateway: the interfaces that others use.
2. Proofs on demand: only what the requested entry points reach, cheapest method first.
3. Types for `self` and attributes, which the survey shows matter most.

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
