# Design: a reversible front end for Python, and a type layer on top of it

The goal has two halves, in this order of priority:

1. **Types for many functions.** Put Rattle-style refinement types on ordinary Python functions, and have AnTT check them.
2. **Ports of single functions.** Turn a function into Rattle, with a proof that both compute the same.

Both rest on the same base, which is built and tested here: a small core AST with exact meaning, and a
reversible translation from Python to it. This file says what is built (sections 1 to 7), what is only
designed (sections 8 to 11), and what has to be trusted (section 12).

| Part | State |
|---|---|
| Front end, residual, inverse, checker, evaluator (`pyport/`) | built, tested |
| Hash index and lock file (`index.py`, `lock.py`) | built, tested; every result says "not proved" |
| Core AST and evaluator in AnTT (`antt/`) | built; AnTT admits all of it, with no axiom and no hole |
| Survey of the standard library (`survey/`) | built, measured |
| Type layer, subtree results, per-function porting proofs | **designed only** |

Commands: `./run_tests.sh`, `./run_tests.sh --faults`, `antt/check.sh [--no-cache]`,
`python3 survey/survey.py`, `python3 -m pyport.lock write|check`. Python 3.12 or later, standard library only.

## 1. The pair and its laws

This is the rRETL pair of section 2 of [HOTSWAP.md](https://github.com/punnerud/rattle/blob/arm64-macos/HOTSWAP.md):

```
fwd : Python source -> core AST          rex : Python source -> residual
inverse : (core AST, residual) -> Python source
```

| Law | Statement | How it is held |
|---|---|---|
| Nothing is lost | `inverse(fwd(x), rex(x)) = x`, byte for byte | `forward` checks it on every source, and rejects if it fails |
| Putback, core | `fwd(inverse(y, r)) = y` for an edited `y` | `putback` checks it on every edit, and raises `NoFit` if it fails |
| Putback, residual | `rex(inverse(y, r)) = r` | reported as `exact`; see below |

These laws are **tested and checked at run time, not proved**. The pair is Python code, and a proof would have
to be about AnTT code.

**One description of the syntax.** `layout.py` prints a core AST as tokens. `forward` compares that with the
source's tokens and keeps the differences, and `inverse` uses the same printer. There is no separate parser
and printer that could disagree.

**When `exact` is false.** Some spelling cannot survive an edit. If `0xEF` becomes `0x10`, nothing shows that
the digits were capitals. The core law still holds, and only the residual is renewed. In the test that changes
every integer literal, 4 of 170 edits are of this kind and none is refused.

**What is refused.** An edit that removes a statement with a comment raises `NoFit`, since the comment would
vanish. So does an edit that breaks a type, or that has no Python spelling. Inserting or removing statements
needs a step that realigns the residual. That is not built.

### The residual

It is plain JSON, keyed by the place in the core tree, and holds only what the core lacks:

- gaps between tokens that differ from the default layout: spaces, comments, blank lines, `;`, `\`;
- docstrings and error messages;
- choices of spelling: redundant parentheses, `x += 1`, `elif`, an annotation on a local variable, a trailing
  comma, how many arguments `range` was given;
- **how** a literal is written, never **which** it is: `0xEDB88320` gives "prefix 0x, capitals".

An annotation on a local variable is kept as "there is one". Its type is computed from the core.

## 2. The core AST

`pyport/core.py` has the nodes. Their meaning is `pyport/evaluate.py`, and again `antt/src/Eval.antt`.

**Values:** unbounded ints, bool, bytes, and lists of int, bool or bytes. A list of lists is rejected.

**Every choice that differs between languages has a name of its own:**

| Python | Core | Meaning |
|---|---|---|
| `a // b`, `a % b` | `floordiv`, `floormod` | rounds down; the remainder has the sign of `b` |
| none | `truncdiv`, `truncmod`, `lshr64` | for a back end; the printer refuses them |
| `a >> n`, `a << n` | `ashr`, `shl` | arithmetic, unbounded; `n < 0` is a ValueError |
| `a & b`, `a \| b`, `a ^ b`, `~a` | `bitand` .. `Inv` | endless two's complement |
| `a and b`, `a or b` | `and_value`, `or_value` | the value is an **operand**, and later operands may not run |
| `a < b <= c` | `Cmp` | each operand once, stops at the first false link |
| `if x:` with `x` not a bool | `Prim truth` | the truth test is explicit |
| `xs[i]` | `Index` | counts from the end if `i < 0`; else IndexError |
| `xs[i:j]` | `Slice` | clamps, never an error |
| `a + b` on sequences, `s * n` | `concat`, `repeat` | not `add` and `mul` |
| `xs[i] = e` | `SetIndex` | `e` is evaluated before `i` |
| `for i in range(..)` | `ForRange` | bounds once; assigning `i` in the body does not steer the loop |

**Errors are outcomes.** A run gives `ok value`, `err kind`, or `no fuel`. The kinds are ZeroDivisionError,
IndexError and ValueError. An error ends the function, since `try` is outside the subset. The message is in the
residual. Not modelled: MemoryError, RecursionError, OverflowError from a huge shift, KeyboardInterrupt.

**Lists are values in the core.** In Python they are shared objects. So `forward` rejects every program in which
two names could share a list that changes: changing a parameter, returning a parameter, `b = a` with a later
`append`, and changing a list while looping over it.

**Rejected, always with a place and a reason:** whatever is not listed above. `tests/negative.py` has 79 cases.
Types are required on parameters and results, and a variable has one type. A variable that may be unassigned
is rejected, and so is a function that may reach its end without a `return`.

**One assumption about callers.** An argument has exactly its annotated type. `True` passed for an `int` is
outside the claim.

## 3. Tests

All random input is seeded. Counts are cases, from `./run_tests.sh`.

| Check | Cases | What it does |
|---|---|---|
| roundtrip | 378 | samples, reformatted samples and random layouts come back byte for byte |
| residual is lean | 85 | nothing that the core has is kept in the residual |
| samples | 5,520 | 22 functions on random arguments, against CPython: values and errors |
| corners | 199 | 30 small functions, each aimed at one rule of Python |
| random programs | 1,500 | 6,000 runs against CPython; 3,026 of them end in an error |
| core edits | 186 | 12 by hand, 1 rename, 170 integers (166 exact, 4 respelled, 0 refused), 3 that must be refused |
| rejections | 79 | each with a message and a place |
| recheck index | 437 | which edits change which hash |
| lock file | 46 | 14 edits, 5 tool versions, 5 other cases, 22 functions hashed with and without stubs |
| **all** | **8,430** | **0 failed, 59 s** |

**Size of the residual.** The nine samples have 5,410 bytes of source and 3,552 bytes of residual (66%). Of these, 1,361 are
comments, docstrings and messages, and 2,191 are places and JSON. The share runs from 34% to 104%: in `crc32.py` the
residual is larger than the source. A denser format would help, and nothing depends on it.

**Planted faults** (`./run_tests.sh --faults`): 18 faults, each put into both directions where possible so that
the round trip alone cannot see it. All 18 are caught. Three are caught only by `corners`, the functions that
aim at one rule of Python each: the order of value and place in `xs[i] = e`, a chain that evaluates every
operand, and a loop steered by its own variable. Ordinary sample functions would have missed them.

## 4. The AnTT model

`antt/src/Core.antt` is the core AST as data types. `antt/src/Eval.antt` is the evaluator.

- **The integers are Rattle's.** The model uses `ℤ` of `rattle/logic/semantics/integers/src/Integer.antt`, the one
  that Rattle's contracts speak of. Its `/ℤ` rounds toward zero, and its `floor_div` takes a positive divisor. So
  Python's `a // b` with `b < 0` is `(-a) // (-b)`.
- **AnTT's own `native.Int` is a third rule.** Its `/` is Euclid's (`antt/lib/native/src/Int/Defs.antt`). Three
  divisions in reach is why the core never says just "division".
- **No nested data type.** A type cannot hold itself inside `List` (`antt/docs/primer-language.md` 4.5). Expression
  lists are types of one `mutual` block, and a value needs none, since lists of lists are rejected.
- **Termination.** Recursion in AnTT is structural. Expressions and blocks recurse on themselves. A `for` is a fold
  over its items and needs no fuel. A `while` is a fold over a number, its fuel, and gets its body as a function.
  Calls recurse on a depth.
- **What fuel means.** `no_fuel` is an answer of its own, never an error or a value. A theorem says "for some
  fuel", or gives a measure.

**State.** `antt/check.sh --no-cache src` admits 408 declarations in 7 modules, with 0 rejected and 0 holes, in 5 s. Among
them are 231 runs (32 of samples, 199 of corners) whose answers CPython gave, checked by computing. Two faults planted in
a copy were refused: a wrong division (7 declarations not admitted) and a chained comparison that does not stop (25).

`Theorems.antt` has three theorems for **all** inputs, one over a loop, made before the priority changed. They
show that the shape works. No more are planned in this stage.

## 5. Porting a function (second priority, designed)

The per-function theorem, for a function `f` with the core `C`:

```
(x : args) -> Fits x -> run C fuel x ≡ ok (twin x)          the model equals the twin
ensures { result ≡ specs.twin x }                            the Rattle function's contract
```

- **The twin** is a plain AnTT function between the two. Rattle's verified compiler does the same:
  `rattle/examples/exprc/specs/Twins.antt`, with the contract `word result ≡ twin.eval self.now` in its README.
  The twin need not be trusted, since both sides are proved against it.
- **Loops** need an invariant and a measure in `proofs/Invariants.antt`, as in `rattle/docs/REFERENCE.md`, "A loop".
- **Unbounded ints.** Rattle has no big integer type in its library, so there are three ways:
  1. `requires` bounds under which nothing overflows. Each `+` is then a goal that Rattle poses anyway
     (REFERENCE.md, "Operators need a proof"). The theorem holds only within the bounds.
  2. `checked_add` and its kin (`rattle/library/core/src/num/unsigned/arithmetic.rt`), with "too large" as an extra
     outcome. The theorem covers all inputs and says when the port gives up.
  3. A `Vec<u64>` of limbs. `rattle/library/core/specs/Numbers/Limbs.antt` has a model to start from.

  Start with 1. Python's errors become a `Result`, since a Rattle panic ends the process.
- **Data types** are part (a) of the pilot: a pair between `ℤ` in a range and `i64`, and between `List ℕ` and
  `Vec<u8>`.

## 6. The recheck index

`pyport/index.py` gives each function in the subset two SHA-256 hashes over one canonical JSON text of the core:

| Hash | Covers |
|---|---|
| interface | name, parameters with types, return type, and the contract (a slot, empty today) |
| body | the statements |

- **Comments and layout change nothing.** The hashes see only the core. `0x7F` and `127` are the same.
- **Any change to the core changes a hash.** Tested by editing each integer, operator, comparison and name of the
  samples, one at a time.
- **Renaming a local variable changes the body hash.** This is deliberate. Names are in the core, and a proof may
  name them, as Rattle's loop invariants do. It can cause a recheck too many, never one too few.
- **Renaming a parameter changes the interface.** A contract speaks of it, and a caller may pass it by name.

**The full key** of a result about one function:

1. its interface hash and body hash;
2. the interface hash of each function that it calls;
3. the Python version;
4. the versions of the model, the translator and the checker, and of the trusted list of builtins. Each is the hash
   of the files themselves, so nobody has to remember to raise a number.

**The rule.** A changed body rechecks that function. A changed interface also rechecks its direct callers.

**When the rule is valid.** Only if a proof uses a callee's contract and never its body. The theorems of section 5
run the callee's body inside the model, so they would need the callee's body hash in the key too. Test results
need the same, since a test runs everything below it.

**Recursion.** A recursive function has itself among its callees. Its own interface is in its own key already. In a
cycle, each function depends on the others' interfaces only, so keys never refer to each other in a circle.

**When a function must always be rerun.** A hash of text cannot cover what is decided at run time. No result is
reused for a function that

- uses `exec`, `eval`, `globals()`, `setattr`, `getattr` with a computed name, or `__import__`;
- has an unknown decorator or metaclass;
- calls a name that something at module level may rebind (a star import, or a name bound twice);
- reads a global that other code may change, unless the result lists that as an assumption.

Monkeypatching from another module cannot be seen at all. It is a standing assumption.

## 7. The lock file

`pyport/lock.py` writes and checks a JSON lock with the standard library alone. So Rattle and AnTT need to run only
for what changed. The checked code is parsed, never imported or run.

**Per function:** kind, interface hash, body hash, callees, assumptions, result, and a subtree hash.
**Per file set:** the versions of section 6, and one root hash over all subtree hashes.

- **The subtree hash is a Merkle hash:** the function's own hashes with its callees' subtree hashes. A recursive
  group is one strongly connected component, hashed as one unit. If the root and the versions match, one comparison
  shows that everything is unchanged.
- **Each function is translated against stubs of its callees,** with their signatures and no bodies. So one rejected
  function does not push its file outside, and a callee's body cannot leak into the caller's hash.
- **A function outside the subset** gets a hash of its tokens without comments and layout. Its body hash also covers
  all module-level code outside functions, such as constants and imports, since it may read them.
- **No collision between the two kinds.** Every hash starts with the format and a tag: `interface`, `body`,
  `source interface`, `source body`. Equal hashes of two kinds would need a collision in SHA-256.

`check` gives one state per function:

| State | Meaning |
|---|---|
| unchanged | the same code, here and in everything resolved below it |
| below | its own key stands, and something that it reaches changed. Only its subtree result is worked out again |
| prove | its own key changed; the reason is printed |
| gone | it is in the lock and no longer in the source |

**Stable across Python versions?** Measured: 2,385 functions (32 of our own and 2,353 from 60 standard library files)
have the same hashes on Python 3.12, 3.13, 3.14 and 3.15. For the core this follows from the format being our own.
For source text it rests on Python's tokenizer, which changed f-strings in 3.12, and may change again. The Python
version is in the key all the same, because the meaning of the code may depend on it.

### What a match means

> The code is the same as when the lock file was written.

It does **not** say that anything was proved. Today the result is always `not proved`. Later, when the field can say
`proved`, a match still says nothing about whether the proof was real: anyone who can edit the lock file can write
that word. The hashes are not secrets, so they don't help. The options:

| Option | What is then trusted | Cost |
|---|---|---|
| CI alone writes the lock, and rejects changes to it by people | CI and the rules of the repository | small |
| CI signs the lock, and `check` verifies the signature | CI's key | small; the standard library has no public-key signatures, so `check` needs a tool |
| CI proves everything again on a schedule | CI's last full run; a false entry lives until then | a full run each time |
| The proof is kept beside the lock, and AnTT checks it again | AnTT's checker and the statement | storage, and a check that is cheaper than a search |

Recommended: CI writes the lock, with a full run every week. Keep the proof objects once there are any. AnTT's own
cache is no substitute: the integrity of its directory is part of what a verdict rests on (`antt/docs/what-accepted-says.md`).

## 8. Coverage of the standard library

`survey/survey.py` reads the installed library (3.15.3) as text, without the test suites. "Blockers" are all
constructs of a function that the front end rejects, where the front end itself stops at the first. The real
front end was run on every function to check them.

| | Functions | Share |
|---|---|---|
| Functions and methods (694 modules; 12,606 are methods) | 16,266 | |
| Accepted whole today | **2** | 0.01% |
| Fully annotated (but for `self`) | 711 | 4.4% |
| With any annotation | 770 | 4.7% |
| Blocked by missing types alone | 102 | 0.6% |
| With an obligation in the body: index 3,013, division 1,409, shift 37 | 4,006 | 24.6% |

Of the 102, 67 call no other Python function. The front end accepts 63 of those under some choice of types.

**The subset is a porting language, not a checking language.** Real Python is objects, attributes, strings and None.
No single feature changes that:

| Reason | Blocks | Alone | Best order: accepted after this step |
|---|---|---|---|
| no type annotations | 15,555 | 100 | 1: 102 (0.6%) |
| `self` or `cls`: objects | 12,492 | 0 | 2: 284 (1.7%) |
| attribute reads | 9,979 | 0 | 3: 664 (4.1%) |
| None | 8,538 | 0 | 6: 1,532 (9.4%) |
| method of a value of unknown type | 7,865 | 0 | 4: 912 (5.6%) |
| str | 7,409 | 0 | 5: 1,248 (7.7%) |
| calls for their effect | 6,411 | 0 | 7: 1,936 (11.9%) |
| module-level names read as values | 4,990 | 3 | 13: 5,370 (33.0%) |
| method of `self`, `cls` or `super()` | 4,767 | 0 | 8: 2,675 (16.4%) |
| tuples | 4,005 | 0 | 11: 4,283 (26.3%) |
| default or keyword-only parameters | 3,679 | 0 | 10: 3,805 (23.4%) |
| builtins outside the subset | 3,665 | 0 | 12: 4,820 (29.6%) |
| attribute writes | 3,198 | 0 | 9: 3,254 (20.0%) |
| keyword or `*` arguments | 2,979 | 0 | 17: 7,714 (47.4%) |
| other errors, or computed messages | 2,426 | 0 | 15: 6,538 (40.2%) |
| `try` | 2,124 | 0 | 18: 8,302 (51.0%) |

"Alone" is how many functions have this as their only blocker. The order is greedy, the better of a forward and a
backward search, so it is good and not proved best. It takes 18 features to reach half. "Accepted" is an upper
bound here, since nobody can see type errors in code without types.

### Whole call subtrees

Calls are resolved only where the source is clear: a function or class of the same module or a `from` import, or
`module.name`.

| Functions whose whole subtree is .. | Functions | Share |
|---|---|---|
| inside the subset, types and all | 2 | 0.01% |
| inside, if every function had types | 68 | 0.4% |
| .. and every builtin had a hand-written type | 74 | 0.5% |
| .. and every C function too | 80 | 0.5% |
| made of resolved calls only, whatever the syntax | 4,139 | 25.4% |

| Unresolved calls, by group | Subtrees that reach one | Functions that make one |
|---|---|---|
| method of a value of unknown type | 8,574 | 7,873 |
| method of `self`, `cls` or `super()`, which a subclass may replace | 4,775 | 4,775 |
| name bound more than once, as by a C version | 1,824 | 1,299 |
| name that the module does not bind (star import, submodule) | 1,801 | 1,546 |
| local value or parameter (callback) | 1,634 | 1,039 |
| value held by a module-level name | 533 | 269 |

| Missing callee | Subtrees that reach it |
|---|---|
| builtins | `isinstance` 1,982, `TypeError` 1,111, `type` 949, `getattr` 713, `hasattr` 651, `str` 578, `ValueError` 571, `super` 447, `next` 388, `iter` 341 |
| C functions | `sys.audit` 83, `_io.BytesIO` 65, `sys._getframe` 65, `time.time` 54 |
| Python functions outside the subset | `re._compile` 232, `re.compile` 118, `inspect.isfunction` 101, `inspect.isclass` 95, `_pydecimal._convert_other` 92 |

- **The obstacle is methods, not depth.** The resolved part of a subtree has a median size of 1, and the largest
  is 56. These sizes are low because unresolved calls end the walk.
- **Few functions wait for one callee.** Only 18 have a single callee as their only obstacle, 13 of them
  `curses.ascii._ctoi`.
- **A type for `self` is worth most.** It resolves attribute reads and the two largest groups of calls.
- **Not counted:** calls that no name shows, such as operators on objects, properties, `with` and iteration.

## 9. The type layer (designed)

### 9.1 Partly supported functions

Checking must not need the whole function to be in the subset. A second translation, beside the porting one, turns
an unsupported expression or call into an explicit node and goes on. **The porting path keeps rejecting.** The two
must not share a switch that could be set wrongly. A core with an `Unknown` node is another type, which the porting
path cannot take.

`Unknown(reads, why)` is an expression with any value of any type and any effect. After it, the checker must forget:

| What | Forget | Keep |
|---|---|---|
| its value | everything | nothing; `isinstance` or a proved type narrows it again |
| local names | nothing, if they hold int, bool, bytes, str or None | facts about those: no callee can rebind a local name |
| local names that a nested function rebinds (`nonlocal`) | everything | |
| lists and other mutable objects | contents and length of each that the call could reach: arguments, what is reachable from them, and any object that has ever escaped | an object made here that has never been passed, stored, returned or captured |
| aliases | a fact about a list is a fact about the object, so it goes for every name that may share it | |
| attributes | all attributes of all escaped objects, `self` among them | |
| globals and module attributes | everything, the meaning of global functions and builtins too | unless the assumption "not rebound" is listed |
| control | it may raise **any** exception, and it may never return | facts after it hold only on the path where it returned |

- **Exceptions.** A `raises` clause of a function with an unknown call can only be "anything", unless the call has a
  type. Inside `try`, each unknown may jump to the handler, so the handler starts from what holds before **each** of
  them.
- **An unsupported statement** (`with`, `match`, `del`, `async`) is an unknown that may also assign each name that it
  stores to. Those are read from the syntax. If it contains `return`, `break` or `continue`, that exit is possible.
- **Operators are calls.** `a + b` on values of unknown type may run any code. With both known to be ints it is
  arithmetic.
- **Generators and `await`** hand control to others at each `yield` or `await`. Forget as for a call.
- **Threads** can change shared objects between any two steps. "No other thread changes this" is a listed assumption.

Forgetting is sound only if it is complete, so it is written once, as one function `forget(state, node)`, and tested
with planted calls that change each kind of thing in the table.

### 9.2 Where types come from

| Source | Status until proved |
|---|---|
| obligations of the body: `x // y` needs `y != 0`, `xs[i]` needs `-len(xs) <= i < len(xs)`, `x << n` needs `n >= 0` | **required**: they follow from the meaning of the code |
| existing annotations | guess. Python does not enforce them |
| callers: what they pass, and what they do with the result | guess, and a claim that covers only the callers that were seen |
| values seen in tests | guess. Good for ranges and for refuting |
| an LLM's suggestions | guess. It never decides anything; it proposes a statement that the prover then tries |

An obligation is either proved from the types, or moved to the caller as a precondition. Moving it is a choice about
the interface, so it must show up there. A type that nobody can satisfy (`0 < x < 0`) proves everything, so each
precondition is also checked to have an example.

### 9.3 Where types are written

```python
from typing import Annotated
def lower_bound(xs: Annotated[list[int], "sorted(xs)"],
                x: int) -> Annotated[int, "0 <= result <= len(xs)"]: ...
```

- **Inline**, with `Annotated` and a string. Type checkers ignore the string, and it costs nothing at run time. Names
  inside it are the parameters, `result`, and `old(xs)` for a changed argument.
- **Sidecar**, `module.pyr` beside the module, for code that can't be edited. It has the form of a `.pyi` file, with
  the same strings, and `requires`, `ensures` and `raises` lines for what belongs to no single parameter.
- **If both exist,** they must agree or the function is refused. Silent precedence would hide a mistake.
- **The interface hash** covers the parsed types, not their text. So moving a type from a sidecar to the source
  rechecks nothing.

### 9.4 The type language

| Kind | Written | In AnTT |
|---|---|---|
| int range | `0 <= x < 256` | `≤ℤ`, `<ℤ` |
| length | `len(xs) == 12`, `len(xs) <= n` | `length` of `native.List` |
| relation | `lo <= hi`, `0 <= i < len(xs)` | the same, over several parameters |
| items | `all(0 <= b < 256 for b in xs)` | `(i : ℕ) → i < length xs → ..` |
| sorted | `sorted(xs)`, `sorted(xs, strict=True)` | as `Sorted` in `antt/src/Probe.antt` |
| None | `int \| None`, with `result is None` in a condition | `Option` |
| result | `result == max(a, b)`, `len(result) == len(xs)` | an equation |
| exceptions | `raises ValueError if n < 0`; `raises nothing` | the outcome is `err` only if .. |

- **It is small on purpose:** linear arithmetic, lengths, one level of "for all items", and `and`, `or`, `not`,
  `implies`. No user-defined predicates at first, and no "exists".
- **`raises` has two readings.** "Only if" is the default: the error implies the condition. `iff` also claims the
  converse.
- **Not listed means unknown, not absent.** A function without a `raises` line may raise anything.

### 9.5 Results

| Result | Meaning | Who establishes it |
|---|---|---|
| **proved** | the obligation holds for all inputs of the stated types | **AnTT.** It checks the proof term, whoever found it |
| **refuted** | an input of the stated types breaks it | an example. The evaluator and CPython both run it, and AnTT can confirm it by `refl` on `run` if the function is in the subset |
| **unknown** | neither | nobody. A run-time check is put in, or it is listed as an assumption |

- **What AnTT does not check:** that the obligations are all there, and that they mean what the Python code means. That
  is the translator's and the generator's work (section 12).
- **A counterexample from a tactic is only a hint.** It is a value for each unknown in the goal, perhaps one that the
  program can't reach. It counts as a refutation only after it has been run.
- **A run-time check** tests the condition and raises an error of its own, so a caller can't mistake it for the
  function's. `sorted(xs)` costs time on every call, so those are opt-in.

### 9.6 What AnTT automates today

Read in the documentation, and tried in `antt/src/Probe.antt`:

| Obligation | Tool | Tried |
|---|---|---|
| linear arithmetic on ℕ, with `min`, `max`, `/` and `%` by a numeral | `omega` (`antt/docs/primer.md` 6.3, `primer-tactics.md`) | documented |
| the same on Rattle's ℤ | `omega integers`, with the ruleset of `rattle/logic/semantics/integers/src/Proofs/Integer.antt` | proved: nonzero divisor, next index, middle of a range with `/ℤ` |
| lengths of slices, concatenations, stored lists | `omega lengths` (`antt/lib/native/src/List.antt`) | proved |
| an item after a store | `grind elements` | proved |
| **using** sortedness | `grind integers` with the hypothesis | proved |
| case splits on bools and `Option` | `grind_qf` (`primer.md` 6.9) | documented |
| masks and shifts | `grind bit_laws`, `digit_laws` (`primer.md` 6.10) | documented, ℕ only |
| a false bound | `omega` names values at which it fails | it did: `i = 0`, `n = 1` for `i + 1 < n` |

What is **not** automatic:

- **Python's `//` on ℤ.** `omega integers` failed on the middle of a range with `floor_div`, because the ruleset has no
  rule for it. `(lo + hi) // 2` is everywhere, so two lemmas about its positive and negative part come first.
- **Loop invariants.** No tactic does induction (`primer-tactics.md`, on `grind`). Guess them from templates (ranges of
  the loop variable, `len` unchanged, accumulator bounds) and from an LLM, then prove them.
- **Products of two unknowns** are unknowns to `omega`.
- **Proving that a function sorts.** Rattle has specifications (`rattle/library/core/specs/Sequences/Sort.antt`), but the
  proof is by hand.

### 9.7 Metrics for the next stage

| Metric | Definition | Guard against a good-looking number |
|---|---|---|
| useful types | share of functions with a proved type that says more than its Python annotation | `True` and a restated annotation don't count |
| automatic proofs | share of obligations proved with no hand-written step | report refuted, unknown and "precondition moved to the caller" beside it |
| time per function | wall time, median and 95th percentile, one thread | unknowns included, with their time limit |
| recheck time | from saving an edit to the new verdict, for a comment, a body and an interface edit | cold and warm cache apart |
| unknown share | share of calls and expressions that became `Unknown` | without it, coverage means nothing |

Use a fixed, published sample of functions, drawn at random before any work on them.

## 10. Whole call subtrees (designed)

**Two results per function:**

- **own:** its obligations hold *if* its callees keep their types;
- **subtree:** that is true of everything that it can reach, too.

A subtree is **verified** only if every function in it has the own result `proved`, and nothing in it is unknown,
checked only at run time, or assumed. Otherwise the result is `rests on`, with the exact list: the C function, the
untyped library function, the dynamic call with its line, the run-time check, or "not rebound". Such a list is a union
over the subtree. It is never shortened to a count.

### 10.1 Order, and recursion

1. Build the graph from resolved calls. An unresolved call is an edge to an assumption.
2. Find the strongly connected components. `lock.py` does this already.
3. Work from the bottom up, one component at a time.

**Recursive functions could justify each other in a circle:** `f` keeps its type if `g` does, and `g` if `f` does. What
makes it sound depends on the claim:

| Claim | Meaning | Needed for a component |
|---|---|---|
| **partial** | *if* the call returns, the result has its type, and no obligation fails on the way | assuming the types of the component's functions at inner calls is sound, by induction on the number of steps that a run has taken. In the model that number is the fuel: prove the type at fuel `n + 1` from the types at fuel `n` |
| **total** | it also returns | a measure that falls at every call inside the component, and one for each `while` loop. In AnTT: recursion on fuel with a bound, or `WellFounded.fix` (`antt/lib/src/WellFounded.antt`) |

- **Partial correctness is the default,** and each result says which of the two it is. "Verified" without the word
  "total" never means that the function ends.
- **The step matters.** The induction is valid only if every call uses up a step. The model's `run` does, since each call
  lowers the depth. A rule that lets a function assume its own type at the *same* fuel would prove anything.
- **Obligations stay inside the claim.** A partial type of a function that never returns holds for its result, but its
  obligations on the way must still hold.
- **A component has one subtree result.** If one member is unknown, all of them rest on it.

### 10.2 The trusted list

Builtins and C functions have no body to check. Their types are hand-written in **one** file, `pyport/trusted.json`,
which has the subset's 10 today. Every entry is an axiom, so:

- it is written as the weakest type that is useful, with its exceptions;
- it is tested against CPython on generated inputs, errors and edge values too. A test that fails is a wrong axiom; a
  test that passes proves nothing;
- its hash is in every key, so a changed entry rechecks what rests on it. Today any change rechecks all; a key with only
  the entries that a function uses is the next refinement;
- each subtree result lists the entries that it uses, as "trusted", apart from its assumptions.

The survey gives the order: `isinstance`, `type`, `getattr`, `hasattr`, `str`, `next`, `iter`. The first needs a rule
that narrows a type, rather than an entry.

### 10.3 Calls whose target is not known

| Call | What it takes |
|---|---|
| callback parameter | a type on the parameter, `Callable` with the same strings. Each caller then proves that what it passes has that type |
| method of `self` | the type in the class is a promise for all subclasses. Each subclass that is seen must prove at least that, with weaker preconditions and stronger results. Subclasses that are not seen are an assumption, unless the class or method is `@final` |
| method of a value | the value's class, from its type. Then as above |
| `getattr` with a constant name | an attribute read |
| `getattr` with a computed name, `eval`, a decorator's result | an assumption, and an `Unknown` |

### 10.4 With the recheck index

1. A changed body: prove that function again. Its interface is the same, so no proof above it is redone.
2. Then work out the subtree results again, upward from that function. This is a walk over the graph with unions of
   lists, with no prover.
3. A changed interface: prove the direct callers again too. If a caller's interface changes as a result, continue with
   its callers.

`lock.py` shows this split already, as `prove` and `below`. The tests cover a body edit deep below: one function to
prove, four where only the subtree result changes.

If the body is changed so that its own proof now *fails*, everything above keeps its own result and loses "verified".
The list then names the failing function.

## 11. Next step

1. Two lemmas about `floor_div` for `omega`, so that Python's `//` is as easy as `/ℤ`.
2. The checking translation with `Unknown` and `forget`, first for functions without `self`. Measure the unknown share.
3. Obligations for division, indexing and shifts only, with no written types: prove, refute or move to the caller. The
   survey finds such obligations in 4,006 functions, so this says something about a quarter of the library before anyone
   writes a type.
4. Then objects: types for attributes, and for `self`. The survey says that nothing else opens as much.

## 12. What is trusted, and what is not proved

| Trusted | Why, and what stands against it |
|---|---|
| Python's `ast` and `tokenize` | they define what the source says |
| `front.py`: that the core means what the Python code means | **not proved.** Compared with CPython on samples, corners and random programs |
| `evaluate.py` and `Eval.antt`: that the model is Python | **not proved**, and it can't be, since Python has no formal meaning to prove it against. Both are compared with CPython. The two are written separately and are not proved equal |
| `check.py`: no type error can arise in a checked core | tested; not proved in AnTT |
| `emit_antt.py`: core to AnTT text | tested through the runs that it writes. It drops names |
| AnTT's kernel, with its native numbers | `"native-extensions": ["nat"]`: what these compute is trusted |
| SHA-256 | no collisions |
| Assumptions about the program | no monkeypatching, no other threads, arguments of exactly the annotated type |

Nothing here is a proof about Python code as CPython runs it, and no Rattle code has been written in this part.
