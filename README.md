# rattle-types

A type system on a shared core tree, with Python as the first language adapter (`pyport/`; the language-neutral part
is `shared/`). Rattle-style types for ordinary Python functions, checked by [AnTT](https://github.com/punnerud/rattle), Rattle's
proof checker. The goal is to give **many** Python functions types such as `0 <= i < len(xs)`, prove them
automatically where possible, and recheck only what changed. Porting single functions to Rattle comes second.

> **Status: milestone B built, and it moves almost nothing on the sample.** For division, indexing and shifts in ordinary
> code, AnTT proves 25% of the obligations that are not trivial, on a fixed random sample of the standard library.
> Almost all of these rest on stated assumptions about types. Milestone B adds checking across modules (calls resolved,
> callees' checked interfaces, gateways per module, the receiver and its attributes, more map keys): tested against
> CPython and with planted faults, but on the fixed sample it proves one more obligation (a trivial one) and settles
> no more without assumptions. Written types are designed, not built.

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
| Across files (milestone B): names qualified by module, imports followed, calls resolved, each function's checked interface used by its callers, gateways per module, one verdict per module (`shared/project.py`, `pyport/project.py`) | tested against CPython, with planted faults; measured |
| Methods: the receiver as an instance of its class, attribute kinds from the class, `self.f()` resolved (`pyport/project.py`) | tested against CPython, with planted faults |
| Lock file across files: interfaces used, gateways, module verdicts; still checked by plain Python | tested |
| Shape hashes and stored subtrees (`shared/hashing.py`) | tested, measured; no result is reused by them yet |
| Written types, whole call subtrees as proofs, Rattle functions in the same tree | designed in [DESIGN.md](DESIGN.md), or planned |

The subset is small: int, bool, bytes and flat lists, with annotations. Everything else is rejected with a place and a
reason. Of the 16,266 functions in Python's standard library, 2 fit it whole. So the checking path does not reject a
function for one unsupported line: it treats that line as unknown and checks the rest.

On the fixed sample of 300 library functions (816 obligations):

| | Proved | Moved to the caller | Refuted | Unknown |
|---|---|---|---|---|
| all | 281 | 26 | 0 | 509 |
| without the 105 that a trivial check settles | 176 (24.8%), 13 with no assumption | 26 | 0 | 509 (71.6%) |
| milestone B, all | 282 | 25 | 0 | 505, and 3 not tried |
| milestone B, without the 106 that a trivial check settles | 176 (24.8%), 13 with no assumption, 15 with no guessed one | 25 | 0 | 505 (71.2%), and 3 not tried |

Milestone B's results: [survey/SAMPLE-B.txt](survey/SAMPLE-B.txt) and DESIGN.md 11.4, with what a recheck saves when one
library function changes (with gateways, 1 to 9 functions to work out again; without, 17 to 481).

Median 0.32 s per function, 95th percentile 1.7 s, proofs checked by AnTT included.

## Try it

Python 3.12 or later, standard library only (the checking path also reads 3.10 and 3.11 code, untested there). The scripts
run at low priority on a Mac.

```sh
./run_tests.sh             # all checks, about a minute
./run_tests.sh --faults    # planted faults that the checks must catch, about two minutes
./run_tests.sh --loose     # the checking path and milestone B, about 8 minutes; with --faults, its planted faults (--part=0/2 and 1/2: halves, about 13 minutes each)
python3 -m pyport.lock write my.lock samples/*.py
python3 -m pyport.lock prove my.lock samples/*.py      # needs AnTT; the results of each obligation
python3 -m pyport.lock check my.lock      # what changed since, and why; never runs the checked code
python3 survey/survey.py
python3 survey/measure.py  # needs AnTT: the fixed sample of 300 library functions; it goes on where it stopped
python3 survey/recheck.py  # what one edit in a library module makes work out again, with gateways and without
python3 survey/shapes.py   # how much of the library repeats, by exact and shape hashes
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
