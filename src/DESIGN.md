# Design: a reversible front end for Python, and a type layer on top of it

The goal has two halves, in this order of priority:

1. **Types for many functions.** Put Rattle-style refinement types on ordinary Python functions, and have AnTT check them.
2. **Ports of single functions.** Turn a function into Rattle, with a proof that both compute the same.

Both rest on the same base, which is built and tested here: a small core AST with exact meaning, and a
reversible translation from Python to it. Each section says whether its subject is built or only designed. Section 12
says what has to be trusted, and section 13 what another language would need.

| Part | State |
|---|---|
| Front end, residual, inverse, checker, evaluator (`pyport/`) | built, tested |
| Hash index and lock file (`index.py`, `lock.py`) | built, tested; `lock prove` records what AnTT accepted |
| Core AST and evaluator in AnTT (`antt/`) | built; AnTT admits all of it, with no axiom and no hole |
| Survey of the standard library (`survey/`) | built, measured |
| Checking path: obligations for division, indexing and shifts (`shared/`, `loose.py`, `lang.py`, `refute.py`) | built, tested, measured on a fixed sample |
| Milestone B: units across modules, call results from checked interfaces, receivers and attribute kinds, map keys, gateways, lock file across files, import policy, shape hashes (`shared/project.py`, `shared/hashing.py`, `pyport/project.py`) | built, tested, measured (11.1, 11.4) |
| Written types, subtree results as proofs, porting proofs, Rattle functions in the tree | **designed only** |

Commands: `./run_tests.sh`, `./run_tests.sh --faults`, `antt/check.sh [--no-cache]`,
`python3 survey/survey.py`, `python3 survey/measure.py`, `python3 -m pyport.lock write|prove|check`. The checking path has its own
tests: `./run_tests.sh --loose` and `./run_tests.sh --loose --faults`. Python 3.12 or later, standard library only.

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
| lock file | 48 | 14 edits, 7 tool versions and language fields, 5 other cases, 22 functions hashed with and without stubs |
| **all** | **8,432** | **0 failed, 60 s** |

**Size of the residual.** The nine samples have 5,410 bytes of source and 3,552 bytes of residual (66%). Of these, 1,361 are
comments, docstrings and messages, and 2,191 are places and JSON. The share runs from 34% to 104%: in `crc32.py` the
residual is larger than the source. A denser format would help, and nothing depends on it.

**Planted faults** (`./run_tests.sh --faults`): 18 faults, each put into both directions where possible so that
the round trip alone cannot see it. All 18 are caught. Three are caught only by `corners`, the functions that
aim at one rule of Python each: the order of value and place in `xs[i] = e`, a chain that evaluates every
operand, and a loop steered by its own variable. Ordinary sample functions would have missed them.

**The checking path** has its own tests, `./run_tests.sh --loose`:

| Check | Cases | What it does |
|---|---|---|
| the border | 24 | the shared part imports no adapter and no parser; the porting core refuses nodes of the checking tree; a language with other rules is refused |
| forget | 64 | 44 planted changes, each confirmed to fail in CPython, after which nothing may be proved without a listed assumption; 18 cases where nothing is lost and all is proved; easy obligations are called easy; a store into a map |
| trusted lists | 17,372 | each entry of `lang.py` against CPython on random arguments |
| arithmetic | 3,000 | the helper never sees a contradiction in formulas that small numbers satisfy |
| results in the lock | 39 | 10 edits, each also behind forged hashes: no result outlives its obligation |
| the same in every process | 22 | the obligations of the samples, worked out in two processes with other hash seeds, are equal: else no stored result could be found again |
| through AnTT | 19 | 9 functions with known results, and 7 false statements that AnTT must refuse |
| random programs, loose | 3,600 | 300 programs, each run 12 times in CPython with every obligation watched. 1,839 obligations failed in those runs. None of them was proved, except 72 proved under the assumption that an argument's length is not changed by unknown code, or that two arguments are not one object, which these programs break on purpose. 860 were moved, and in each of those runs the caller broke the precondition |

**Planted faults** (`--loose --faults`): 27, all caught. 11 make `forget` lose too little: names that a nested function
rebinds, lengths of lists, of values of unknown type, module-level names, attributes, keys, operators without their
assumption, objects in a block that an error cuts short, a change seen through one name only, nothing escaping, a
container whose items do not escape. Others: a handler that starts from the wrong state; loops that miss `x += 1` or
`x = 1`; a range that reaches its end; no lower bound for an index; a map taken for a list; an unknown container taken for
a list; four wrong trusted entries; a helper that says yes to everything; a remainder by a negative number said to be
positive; AnTT's refusals counted as accepted; a lock file that does not compare obligations, or that says `proved` if
any obligation is. Before the faults, the run checks that every check passes at its reduced size. A check that fails
anyway would seem to catch every fault: one did, and that hid two weak cases until it was fixed.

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
3. the language and its version, as two fields;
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

### Results

`write` only hashes. `prove` also runs AnTT, and keeps for each obligation: its kind, the result, the assumptions, the
precondition or the example, the attempts with their times, and `proof`, a hash of the full text of every theorem that it
needs, statements and proofs.

- **A function is `proved` only if AnTT accepted every obligation in it.** One that has none is `no obligations`.
- **A changed obligation never keeps an old result.** `prove` and `check` work out each function's obligations afresh and
  compare them with the stored ones: kind, assumptions, precondition and proof hash. This holds even if all other
  hashes match, and is tested with forged hashes.
- `check` needs no AnTT. It can say that the theorems are the same, not that AnTT ever accepted them.

### What a match means

> The code is the same as when the lock file was written.

It does **not** say that anything was proved, not even where the lock says `proved`: anyone who can edit the file can
write that word. The hashes are not secrets, so they don't help. The options:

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

## 9. The type layer (9.1 and 9.5 are built for obligations; the rest is designed)

### 9.1 Partly supported functions

**Built:** `pyport/loose.py` (Python to the checking tree), `shared/tree.py` (the tree), `shared/check.py` (the paths, and
the one function `State.forget`), `shared/linear.py` (the helper that searches), `shared/prove.py` (theorems for AnTT).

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

Forgetting is sound only if it is complete, so it is written once, as `State.forget`, and tested with planted calls that
change each kind of thing in the table (`tests/looser.py`), and with planted faults that forget too little
(`tests/loosefaults.py`).

**A type is never assumed in silence.** `a // b` on unknown values may run any code, and `d[k]` may be a map that lacks
the key. Each result lists what it rests on:

| Class | The assumption |
|---|---|
| declared | an annotation is true |
| guess | a value has a kind that its use suggests, such as "`xs`: a text, bytes, tuple or list" for `xs[0]` |
| method | a method that only some builtin kinds have was called on one of them |
| test | a test such as `isinstance` says what it seems to say |
| operators | operators, attribute reads and tests on values of unknown type change nothing that is used here |
| fixed | unknown code does not change the length of an object that it could reach |
| alias | two arguments are not the same object |
| name | a module-level name keeps the value that the module gives it |

Milestone B adds `self`, `closed` and `library` (11.1). Milestone C adds `stub` (a library stub says what the library
does) and `suggested` (a suggested type is true), and sorts all classes into three grades: none, declared, guessed
(11.5, `shared/assume.py`).

- **No guess for `d[k]` with a key that is a text, a tuple or unknown.** The container may be a map, so the result is
  unknown.
- **Assumptions that contradict each other,** or that contradict the path, prove nothing. Such a proof is thrown away.
- **Loops** go to a fixed point over what a turn can change. Facts that hold on each turn are guessed from the code,
  and AnTT must accept that each holds at the start and is kept by a turn.
- **Limits:** 8 paths kept apart, and a budget that counts work, not seconds, so a function always gets the same
  answer. A function over the budget is run again with less care, and is unknown if that fails too.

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

For the obligations of the body there is a fourth result, **moved**: a condition on the arguments alone is enough, and it
becomes a precondition. AnTT accepts that the condition implies the obligation, and that one example meets it.

- **The helper in `shared/linear.py` decides nothing.** It picks the hypotheses. The goal then goes to AnTT, and only
  `kernel_checked` with no hole, no assumption and no error counts as proved.
- **Refuted** needs a run. `pyport/refute.py` runs our evaluator on our core tree, and only for functions that the porting
  front end accepts whole. Found code is never imported or run. So almost all failures in ordinary code can only
  be unknown or moved, never refuted.
- **Each attempt is recorded** with its method and its time in microseconds: `search` (the helper), `constants`, `omega`,
  `hypothesis`.

### 9.6 Measured, on the fixed sample

`survey/SAMPLE.txt`, with each site in `survey/sample-results.jsonl`: 300 functions drawn at random from the 3,359 in
Python 3.15.3's library that have such a site, with 868 sites. The seed and the list were written before any work.
Development used 300 other functions.

| Obligations | All | Proved | Refuted | Moved | Unknown |
|---|---|---|---|---|---|
| all | 816 | 281 (34.4%) | 0 | 26 (3.2%) | 509 (62.4%) |
| trivial: no unknown in the goal, such as `x // 2` | 71 | 71 | 0 | 0 | 0 |
| repeated: met before on the same path | 34 | 34 | 0 | 0 | 0 |
| **the others** | **711** | **176 (24.8%)** | 0 | **26 (3.7%)** | **509 (71.6%)** |
| of these, with no assumption | | 13 (1.8%) | | 2 | |

- **Assumptions** behind the other 176 proved: 146 guess a kind from the value's use, 140 that operators on unknown
  values run no code that matters, 37 that unknown code leaves a length alone, 25 that a method name means a builtin kind,
  5 that two arguments are not one object, 4 that a test means what it says, 3 that a module-level name is not rebound,
  and 1 a declared type.
- **Why unknown:** an item by a text key, where a map may lack it (163); the result of a call (110); an attribute or its
  length (77); an item or slice of a container (41); a number or length that a loop changes (38); a length that an
  unknown call may change (27); an argument of which nothing is known, and a condition that could not be moved (25).
- **Refuted: 0.** Refuting needs a run, and only functions in the porting subset are run. The sample has none.
- **Unknown nodes:** 826 of 24,992 (3.31%). One function was over the budget and has no result for its 8 sites.
- **Time per function,** for the checker and AnTT together: median 0.32 s, 95th percentile 1.72 s, at most 8.7 s. Without
  AnTT: median 0.016 s, 95th percentile 1.47 s. AnTT is one run per function: median 0.35 s, 95th percentile 0.40 s.
- **Attempts:** the helper searched 625 times and found 307 proofs. AnTT checked theorems by constants (71, median
  6.1 ms), from a hypothesis (36, 1.0 ms) and by `omega` (200, median 7.1 ms, 95th percentile 22 ms). It refused none
  that the helper expected. So far the helper is the limit, not AnTT.
- **65 of the 300 functions** have every obligation proved, under their assumptions.

### 9.7 What AnTT automates today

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

- **Python's `//` and `%` on ℤ** were not. `antt/src/Floor.antt` now has the lemmas, and `omega floors` proves
  `(lo + hi) // 2`, `i % len(xs)` and `x & 255`. A divisor that is no numeral needs its lemma named at its arguments.
- **Loop invariants.** No tactic does induction (`primer-tactics.md`, on `grind`). Guess them from templates (ranges of
  the loop variable, `len` unchanged, accumulator bounds) and from an LLM, then prove them.
- **Products of two unknowns** are unknowns to `omega`.
- **Proving that a function sorts.** Rattle has specifications (`rattle/library/core/specs/Sequences/Sort.antt`), but the
  proof is by hand.

### 9.8 Metrics for the next stage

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

## 11. Next steps

### 11.1 Milestone B: across files, with gateways (built; measured in 11.4)

Names qualified by module, imports followed, one verdict per module. **Rattle nodes in the same tree: not done.** Nothing
of it fell out cheaply: the checking tree has no node for a Rattle function, and a Rattle function's contract would need
the type language of 9.4, which is not built.

**The units.** `pyport/project.py` reads a set of modules as text and names each function `module:name` and each method
`module:Class.method`. A call becomes a `tree.Call` node to a unit only where the text leaves no other reading:

| Call | Resolved when |
|---|---|
| `f(..)` | `f` is bound once in the module, by a `def` without decorators, or by `from m import f` of such a name (followed through re-exports) |
| `m.f(..)`, `a.b.f(..)` | `m` is bound once by an import of a module of the project, and `f` is as above in it |
| `self.f(..)` in a method of `C` | `C`'s whole family of classes is in the project (no base that it can't see, no metaclass, no class decorator), `f` is defined once in `C` or in its chain of single bases, no other class of the family defines `f`, and no instance attribute `f` is set. The result lists `closed`: no subclass outside the project replaces `f` |

A name is **open**, and never resolved, if anything may rebind it: bound more than once, `global`, a star import,
`globals()`, `vars()`, `locals()`, `exec`, `eval`, `__import__` or `__dict__` anywhere in its module, or `m.name = ..`,
`setattr(m, ..)` or `delattr(m, ..)` anywhere in the project. Monkeypatching that the project does not show stays a
standing assumption.

**Call results** (`shared/project.py`). Each unit has two results, as in section 10: its own obligations, and its
**interface**: what a caller may take from a call. The interface is worked out by check.py on the callee's own tree: at
every return (and at the end, if the function can reach it, as None) it records the kind of the value, its length if
check.py holds it as a constant, the bounds of an int that is a constant or a sum of naturals, and whether the object is
new, that is, never escaped in the callee. The helper (`linear.py`) is never asked, so an interface needs no proof of
its own; it carries the callee's assumptions, as "in module:f: ..". A call's effects stay unknown: it forgets as an
unknown call does, and only its result is known. A result that is not new escapes in the caller, so later unknown code
may change it.

- **Order.** The units that a unit reaches are worked out first, by strongly connected components of the resolved calls.
  A call inside its own component is **not tried**: the interface of a recursive function is not used for its own calls,
  since that would need the induction of 10.1. The result is the same whatever order the units are asked in.
- **A generator or coroutine** returns an object of kind `other`; a function that never returns has the kind `none`.

**The receiver and its attributes** (section 11.3). In a method of a class whose family the project shows whole, the
receiver is an object of kind `other` with the stated assumption `self`: it is an instance of the class. For an attribute
`x`, the family's class bodies and every `self.x = e` in its methods are read; if every value has one kind by its syntax
alone (a display, a literal, `list()` or the like, or a parameter with a declared kind), reads of `self.x` give that kind,
with a constant length for tuples and texts that all agree, and rest on `closed`: the project shows every place that sets
it. The fact is dropped for a name that is set anywhere else in the project (`b.x = ..`, `setattr(b, "x", ..)`, `del b.x`),
a name that the family defines as a method, property or any value of unknown kind (it may be a descriptor), and for the
whole family if it defines `__getattr__`, `__getattribute__`, `__setattr__`, `__delattr__` or descriptor methods, or if
its module calls `setattr` with a computed name. Reads and stores of such attributes run no code, so they need no
`operators` assumption. Lists in attributes have no length fact: anyone with the object may change them.

**Map keys.** Known keys came from literal maps, stores and `in` tests already. Added: a store `d[k] = v` into a value of
unknown type by a key that no sequence takes (a text, a tuple) records the key, under the guess that `d` is a map; the
keys of a literal map with spreads (`{**a, "k": 1}`); `dict(k=1)`; `d.setdefault(k, v)`, by a field `key` of the trusted
entry that the trusted-list test checks against CPython. Deletion, `pop`, `clear`, `popitem` and unknown calls lose them as
before.

**Gateways.** A module's gateway is one hash (`shared/project.py`, `gateway`) of

- the interface hash of each unit that other modules of the set call, and a hash of the binding of every other name that
  they import from it;
- the hash of the top-level code that does more than define names: everything at module level but imports, docstrings,
  literal assignments, and `def`s and classes without decorators, default values, keywords or code in their bodies. A
  **lazy import** (Python 3.15) moves the imported module's top-level code to the first use, so if any import is lazy,
  all imports with their laziness are part of this hash;
- the names that may be rebound, as above, or `*` for all.

If a gateway is unchanged, the search for what to work out again stops at the module's edge. A unit is worked out again
only if its own key changed: its checking tree (with its module's constants and its receiver's facts), or the interface
hash of a unit that it calls.

**The lock file** (`pyport/lock.py`, format 2) keeps, beside milestone A's fields, each function's interface hash (`face`)
and the interfaces that it used (`uses`), and per file the gateway with its parts, the names that others use (`exports`),
and one verdict for the module: `proved` only if every function in it is proved or has no obligations. `check` works all of
it out again with the standard library and the checker alone, without AnTT, and asks for a new proof wherever an
interface used has changed. A module verdict that its functions do not give is stale.

**Import policy** (`pyport/project.py`). A call from one library (top-level package) into another follows the policy of
the one called: `assumed` by default, where the result lists `library`, "the library runs as its source reads" (no C
version in its place, the version that was read); `boundary`, where it lists a check at run time of the result, which is
named but **not inserted**: inserting it is not built; `verified`, with no assumption. Nothing marks a library as verified
yet. In strict mode only verified libraries are used, and a call into any other is unknown.

**Hashes for reuse** (`shared/hashing.py`). Beside the exact hash of a tree (every field but places), a **shape hash**
numbers local names by first use, so `a - b` and `b - a` differ and a pure rename of locals gives the same hash; and every
subtree has its exact hash, so that a `Store` keeps equal subtrees once. A result may be reused only under `reuse_key`: the
shape, together with the interfaces used, the module's constants, the receiver's facts, and the language. Nothing reuses
a result by it yet: the measurement in 11.4 says how much could be. Rattle nodes are not in the same store: there are
no Rattle nodes in the checking tree (above).

**"Not tried"** is a result of its own: no proof was attempted, because AnTT was not run or the function was over the
checker's budget. "Unknown" means it was tried, and failed.

### 11.4 Milestone B, measured

**Recheck** (`survey/recheck.py`, on the installed library, edited in memory). "Without" is what a build tool does with
files: the edited module and every module that imports it, directly or not, are worked out again whole. "With" is what
the gateways leave: functions whose own key changed. A `body` edit adds a statement and keeps the result; a `result` edit
adds a return of an empty tuple behind a condition that is not known.

| Function | Edit | Modules | Functions | Without | With | Modules visited | Its interface |
|---|---|---|---|---|---|---|---|
| `json.decoder:py_scanstring` | body | 6 | 25 | 17 | 1 | 2 | same |
| `json.scanner:py_make_scanner` | body | 6 | 25 | 18 | 1 | 1 | same |
| `tomllib._parser:skip_chars` | body | 4 | 39 | 39 | 1 | 1 | same |
| `tomllib._re:match_to_datetime` | result | 4 | 39 | 39 | 1 | 1 | same (it was unknown before) |
| `urllib.parse:_splitport` | body | 6 | 231 | 211 | 1 | 1 | same |
| `urllib.parse:_splitport` | result | 6 | 231 | 211 | 7 | 3 | changed |
| `email._encoded_words:decode_b` | body | 29 | 535 | 481 | 1 | 1 | same |
| `email._encoded_words:decode_b` | result | 29 | 535 | 481 | 2 | 3 | changed |
| `email.utils:_has_surrogates` | result | 29 | 535 | 481 | 9 | 7 | changed |
| `email._header_value_parser:get_addr_spec` | body | 29 | 535 | 481 | 1 | 1 | same |
| `email._header_value_parser:get_addr_spec` | result | 29 | 535 | 481 | 4 | 2 | changed |

- The time to find what to work out again, interfaces of the edited module and of the modules visited included, was 0.0
  to 67 s per edit; most of it is check.py on the callees of the large modules of `email`. The old keys are worked out
  beforehand, as a lock file would hold them.
- The `json.decoder` body edit visits 2 modules though its interface is the same: the gateway of `json.decoder` also
  holds the bindings that other modules import from it, and `json/__init__.py` imports `JSONDecodeError` and `JSONDecoder`
  by name; the visit found nothing to work out again there.
- What is "worked out again" here is the key: a function in the "with" column must be proved again. The subtree results
  above it (section 10) are not built.

**On the fixed sample** (`survey/SAMPLE-B.txt`, one run with the code frozen; per site in
`survey/sample-results-B.jsonl`), beside milestone A (9.6):

| Obligations | All | Proved | Refuted | Moved | Unknown | Not tried |
|---|---|---|---|---|---|---|
| A: all | 816 | 281 (34.4%) | 0 | 26 (3.2%) | 509 (62.4%) | (counted as unknown) |
| B: all | 815 | 282 (34.6%) | 0 | 25 (3.1%) | 505 (62.0%) | 3 (0.4%) |
| A: trivial / repeated | 71 / 34 | all | | | | |
| B: trivial / repeated | 72 / 34 | all | | | | |
| **A: the others** | **711** | **176 (24.8%)** | 0 | **26 (3.7%)** | **509 (71.6%)** | |
| **B: the others** | **709** | **176 (24.8%)** | 0 | **25 (3.5%)** | **505 (71.2%)** | **3 (0.4%)** |
| proved with no assumption, A / B | | 13 / 13 | | | | |
| proved with no guessed assumption (only stated ones, or none), A / B | | 14 / 15 | | | | |

Of milestone A's 509 unknowns, 4 left "unknown": 3 are the sites of a function over the checker's budget, now **not
tried** (a reclassification, nothing proved); 1, a store into an attribute that the class shows is a map, has no
obligation. One unknown call result became proved, and it is trivial now: the callee's interface gives the tuple's
length (`pathlib.types:_JoinablePath.anchor`). One moved site became unknown: the receiver is now an object of the
project, no longer guessed to be a map. 4 unknown items by a text changed only their reason. 5 proofs changed their
assumptions, and one of them (`('guess', 'operators')` to `('closed',)`) now rests on no guessed assumption. The whole
run took 514 s of wall time, reading the library and building the project included. Per function, the checker took 418
s in all (A: 83 s) and AnTT 51 s (A: 49 s); median 0.023 s, but two functions took 171 s (`sqlite3.dump:_iterdump`, A:
3.6 s) and 136 s (`difflib:unified_diff`, A: 8.7 s). The time of a function includes the interfaces of the callees
that it is the first to need, each worked out by checking the callee, and their callees in turn; interfaces are kept
in memory, so later functions reuse them. Nothing bounds this yet: a time budget for interfaces is not built, and the
lock file records each interface's hash but no interface is read back from it instead of being worked out.

**Plainly: on the fixed sample, milestone B moves almost nothing.** The machinery works and is tested, and it pays in
code whose callees and classes are simple; the library's functions mostly are not (below).

**On the development set** (the other 300 functions, with AnTT; milestone A's tools on the same set beside it):

| The others | Proved | Moved | Unknown | Not tried | Proved with no assumption |
|---|---|---|---|---|---|
| A | 171 | 44 | 488 | (counted as unknown) | 26 |
| B | 173 | 43 | 473 | 8 | 26 |

Of the 15 fewer unknowns, 8 are a function over the checker's budget, now counted as not tried; 6 are stores into maps
held in attributes, which have no obligation once the attribute is known to be a map (this rests on `self` and `closed`,
which a site with no obligation does not list: a gap in the report); 3 were proved (a key that a test showed, a loop
index, a call result with a known tuple length). One proved site became unknown (`idlelib.pyparse:Parser._study2`,
`code[p]`: in A it rested on three guesses; in B the guess about a method's result is lost; the cause is not found), and
one moved site became unknown because the receiver is now known to be an object of the project, not a guessed map.
Six proofs changed their assumptions: a guess that a method name means a builtin kind became `closed`, or the guesses
about the receiver became `self` and `closed`.

**How much repeats** (`survey/shapes.py`, every function and method of the installed library, 72 s): of 16,266
functions, 14,734 bodies are distinct by exact hash, and 1,904 functions share their body with another. The shape hash
gives 14,791 distinct, since it also covers the parameters, which the exact hash of a body leaves out; 1,905 functions
share a shape. So a rename of locals alone almost never makes two library functions equal: reuse by shape would gain
about one function over reuse by exact hash. Of 271,049 subtrees with something under them, a store keeps 195,480
(72.1%) once.

**Why the gain is small.** Of the calls in the 300 functions, 97 could be resolved, and most interfaces in the library
say nothing usable: functions return values of several kinds, or values that check.py does not hold as constants. An
interface is only the callee's facts, never a guess; giving it more needs written types (9.3) or proofs of the callee's
result (10.1).

**Tests of milestone B** (`./run_tests.sh --loose`): "facts across functions" (planted cases, each first shown to fail in
CPython, and safe cases that must be proved with no more than the listed assumptions), "gateways and the lock" (edits of
one module and what each must change, lazy imports on 3.15, strict mode, the library assumption), "hashes of trees", and
"random programs, project": 300 random programs with helper functions, a class and edits that rebind, patch and spoil,
each run 12 times in CPython with every obligation watched. No proved obligation failed except where it rested on an
assumption that the program broke on purpose (`closed`: a helper sets attributes where the project cannot see).
Planted faults: 13 new ones, one per new rule (a gateway that leaves out open names; a stale interface; a result always
new; attribute facts that ignore outside stores; an unseen base taken as builtin; a replaced method resolved; keys kept
after a deletion; `pop` keeping its key; patches from other modules ignored; no library assumption; the lock ignoring
the interfaces used; top-level defaults and decorators left out of the gateway; a lazy import taken as eager). Each is
caught. Two were missed at first (the open names, and the unseen base) and got tests of their own.

**Not built, or not done, in milestone B:**

- Rattle functions in the same tree, and Rattle nodes in the same hash store.
- Insertion of run-time checks at a `boundary` library; marking a library as `verified` (the policy exists, nothing
  is verified, so strict mode resolves no call into another library).
- Induction for recursive functions: a call inside its own cycle is not tried.
- Reuse of a result by shape hash: the key is defined and tested; nothing reads it back.
- A site with no obligation because an attribute is known to be a map does not list the assumptions (`self`,
  `closed`) that this rests on. *(Milestone C: it does, and a test holds it; the reports count such sites by grade.)*
- A time budget for working out interfaces (two sample functions took over two minutes each). *(Built in C, 11.5.)*
- One regression on the development set is not explained (`idlelib.pyparse:Parser._study2`, above). *(Explained in C,
  11.5: the helper's work budget was reset in the middle of a check.)*
- The checking path reads Python 3.10 and 3.11 code (`ast.TryStar` is guarded; tried on 3.10.18), but the tests run on
  3.15 only.

### 11.5 Milestone C: declared types, and proofs on demand (built; measured below)

Milestone B changed little because the facts that the obligations need were not in the code that it read. C takes
types from where somebody wrote them down, and tries further proof steps only where the first ones fail. The aim is
what is proved **without a guessed assumption**.

**Three grades of a result** (`shared/assume.py`). Every result lists the assumptions that it rests on, as before. They
now fall into three grades:

| Grade | The result rests on | Classes |
|---|---|---|
| none | the trusted parts alone | |
| declared | only what somebody wrote down, or what the project's text shows | `declared` (a written annotation), `stub` (a library stub), and the stated ones of A and B: `name`, `self`, `closed`, `library`, `boundary` |
| guessed | at least one assumption that nobody wrote | `guess`, `method`, `test`, `operators`, `fixed`, `alias`, `suggested` |

A class that `assume.py` does not know counts as guessed, so a new kind of assumption is never taken for a declaration.
A declaration is a **claim, not a proof**: Python does not enforce an annotation, and a stub describes a library from
outside. `declared` and `stub` are therefore assumptions like the others, listed with the text of the claim
(`typeshed: os.path.splitext() gives tuple[str, str]`). The reports show the three grades, and inside the second the
results that rest on annotations and stubs alone.

**Declared types** (`shared/types.py`, `pyport/declared.py`). A declared type is a `Ty`: a kind of the checker (int,
bool, float, text, bytes, list, tuple, map, set, none, or an instance of a class), whether it may also be none, a
tuple's shape, the type of each item, and for a map the keys that it always has. Whatever has no exact kind is `any`:
nothing is claimed, and nothing follows. That covers unions of different kinds, type variables, and protocols such as
`Sequence` and `Mapping`. The adapter reads two sources, with `ast` only:

- **Annotations in the code that is read:** parameters, results, annotated assignments, class-level annotations
  (dataclass fields among them), `self.x: T` in methods, `NamedTuple` and `TypedDict` classes, type aliases.
- **The stubs of typeshed** for the standard library (a clone, read in place; `$TYPESHED` names it; nothing of it is in
  this repository): the same, and overloads. A guard on `sys.version_info` is evaluated for the version that is
  measured (3.15). A guard on anything else keeps both branches, and a name that then has two meanings has none.
  In source a guard may also read a module's own flag (`MYPY = False`, bound once).

What the checker does with a claim (`shared/check.py`): a parameter starts as its declared type; the result of a
call of a declared function or method is its declared result; an attribute of an instance of a declared class has the
declared type of that attribute; an annotated local and a module-level variable with a declaration have theirs; items
of a `list[T]` and values of a `dict[K, V]` are `T` and `V`. A value that may be none is `any` until a test (`is None`,
`is not None`, or its truth) says which. An overloaded function gives the join of the overloads that the call's
arguments allow, by their number, their names and the kinds of literal arguments. A `TypedDict` gives the keys that
are required; unknown code keeps them, and they are lost where the function itself deletes from the map. What the
checker has found itself wins over a claim: a callee's checked interface is used unless it rests on a guess.

What is NOT read from a declaration: lengths of lists, anything about `Sequence`, `Iterable` or `Mapping` values,
generics beyond the item type, `Literal` values, protocols, `ParamSpec`, `Callable` results. A class that extends one of
the language's own containers is not taken as a plain object (its instances are indexed by the container's rules).

**A boundary check for a stub (designed, not built).** A stub's claim about a call result could be checked where the
value enters: `v = lib.f(x)` becomes `v = lib.f(x); assert type(v) is tuple and len(v) == 2`, with one test per part of
the `Ty` that a proof used (kind, shape, a required key; for `list[T]` only the items that are read). The result would
then rest on `boundary` (checked at run time) in place of `stub`. The cost is constant per call for tuples, numbers and
keys. It needs an insertion pass in the adapter, which milestone B also left unbuilt.

**Module-level maps that nothing changes** (`pyport/mapkeys.py`). On the development half, 119 unknown items by a text
or tuple key fell into these groups: a store `x['k'] = v` into a value of unknown type (45); a read by a literal key
from a parameter (7), from an attribute of the receiver (10), from another object's attribute (4, `os.environ` and
`sys.modules`), from a local that a call gave (about 20); a module-level literal map read by a name (5), by a literal
(0); the rest keys by a name in local maps, tuple keys and maps inside containers. Two groups are decided:

- a **store by a text, bytes or tuple into a value of unknown type** has no obligation if the value is one of the
  language's own containers (a map takes any key; a sequence raises a type error, which is no obligation of this
  kind). The site is reported as "no obligation", under the guess that says so. It is not counted as proved.
- a **module-level literal map that is never changed**: `NAME = {..}` with literal keys, bound once, where every other
  use in the project only reads it (`NAME[k]`, `k in NAME`, `.get`, `.keys`, `.values`, `.items`, `.copy`, `len`,
  iteration). Its keys are then known in every function of the module, also after unknown code. The rule is by
  syntax and strict: any other use anywhere (passing it on, another name for it, an attribute `.NAME` in any module,
  an import of the name, `global`, `globals()`) leaves the map as before. It rests on `name` and `closed`.

Everything else stays unknown, with the reason: "a map may lack the key" where the value is known to be a map (a
parameter declared `dict[str, Any]`, an attribute that the class sets to a map), and "an item by a text: the
container's type is not known" otherwise. `.get` and `setdefault` never had an obligation. The lock file does not use
the frozen maps: whether a map is changed is read from every module, and the lock's gateways do not cover that yet.

**Proofs on demand** (`shared/demand.py`), the first part of 11.2. For one function, in this order, each step only for
what the steps before left unknown:

| Step | What is tried | Limit |
|---|---|---|
| trivial | a goal without unknowns: AnTT computes it | AnTT's time |
| omega | the helper picks hypotheses and the loop facts of milestone A's shapes; AnTT's `omega` proves the theorem | the helper's work budget, AnTT's time |
| template | the function is checked again with loop templates as further candidates (`shared/templates.py`) | the checker's budget |
| borrowed | a goal with no proof is tried from the hypotheses of an accepted goal of the same shape; loops are offered the facts of similar functions (`shared/borrow.py`) | 400 hypotheses tried per goal |
| suggestion | candidates from a file that a person or a model wrote at another time | the checker's budget |

Every step ends in AnTT (120 s per run), and only its yes counts. Each result records the step that settled it and
every attempt with its time. Over a limit the result is `not tried`, with the reason; `unknown` means that the steps ran
and failed. The helper's and the checker's limits count work, not seconds, so a result does not depend on the machine.

- **Loop templates:** strict bounds by a length (`i < len(xs)`, `-len(xs) <= i`), the same with a gap of one, two
  numbers that move together (`i + j` constant, `i < j`), a number that follows the count of turns, a start that bounds
  from far. Each is a candidate only: check.py states that it holds before the loop and that a turn keeps it, and AnTT
  must accept both.
- **Borrowed proofs:** a bank keeps, for each theorem that AnTT accepted, the goal's text and the texts of the
  hypotheses that its proof used, with the unknowns named in the order in which they turn up. A new goal with the same
  text is tried with those of its own hypotheses that match the donor's under one naming. The theorem is the new
  goal's own; the donor only says which hypotheses to pick, and the assumptions are those of the new goal's
  hypotheses. Loop facts are kept as text over the function's names (`shared/formulas.py`) and offered to the five
  functions with the most similar code (the fingerprints of `index/features.py`, Jaccard at least 0.15).
- **Suggestions:** `demand.suggest(obligation)` reads `scratch/c/suggestions.json` (or `$SUGGESTIONS`). It calls
  nothing. A suggested loop fact is proved like any other, so a result that rests on one has no new assumption. A
  suggested type is an assumption of the class `suggested`, which is guessed. `survey/ask.py` writes the questions.

**Budgets for interfaces.** Working out a callee's interface now has a budget of its own: 30,000 nodes for one
interface (no loop facts, which an interface does not read), and 90,000 for all the interfaces below one. Over it, the
interface is `not tried`, and so is every obligation that needed it. Interfaces are kept for the whole run. Milestone
B's two functions of over two minutes were not caused by interface trees, though: the check of a callee's interface,
run in the middle of a caller's check, reset the helper's work budget, so the caller went on without one. That is
fixed (a nested check gives the outer budget back as it found it), and it explains the regression that B left open:
with the old reset, `idlelib.pyparse:Parser._study2` gives B's results, and with the fix it gives A's again.

**Measured.** The full tables are in [survey/SAMPLE-C.txt](survey/SAMPLE-C.txt). One run each, with the code frozen
after the tests and planted faults had passed, on the frozen library sample of A and B and on the test half of the
typed sample (`survey/typed-sample.json`: 300 functions with every parameter annotated, drawn once with a seed from 32
installed pure-Python packages, read as text and never imported; 150 for development, 150 for the test). Tuning used
the development halves only.

| The frozen library sample (300 functions, 868 sites) | A | B | C |
|---|---|---|---|
| sites without an obligation | 52 | 53 | 134 (65 of them only under a guess) |
| obligations | 816 | 815 | 734 |
| every proved obligation | 281 | 282 | 298 |
| - with no assumption | 46 | 47 | 47 |
| - only declared or stated assumptions | 2 | 3 | 39 |
| - with a guessed assumption | 233 | 232 | 212 |
| the obligations that are not trivial or repeated | 711 | 709 | 608 |
| - proved | 176 (24.8%) | 176 (24.8%) | 172 (28.3%) |
| - proved with no guessed assumption | 14 (2.0%) | 15 (2.1%) | 24 (3.9%) |
| - moved to the caller | 26 | 25 | 21 |
| - refuted | 0 | 0 | 0 |
| - unknown | 509 | 505 | 412 |
| - not tried | 0 | 3 | 3 |
| seconds for the 300 functions (wall, with reading the library) | | 514 | 250 |
| the slowest function, seconds | 8.7 | 170.7 | 11.4 |

| The typed sample, test half (150 functions, 432 sites) | every lever off | C |
|---|---|---|
| obligations | 391 | 369 |
| every proved obligation | 99 | 108 |
| - with no assumption | 14 | 13 |
| - only declared or stated assumptions | 8 | 29 |
| - with a guessed assumption | 77 | 66 |
| the obligations that are not trivial or repeated | 354 | 330 |
| - proved | 62 (17.5%) | 69 (20.9%) |
| - proved with no guessed assumption | 12 (3.4%) | 28 (8.5%) |
| - moved / unknown / not tried | 10 / 266 / 16 | 7 / 238 / 16 |

What the numbers say, lever by lever:

- **The count of obligations fell, and that is most of the fall in "unknown".** 81 more sites of the library sample
  have no obligation, 60 of them stores by a text key under a guess. The percentages of C are of a smaller total; the
  absolute rows are the fair comparison.
- **Stubs** mostly replace a guess by a claim: "only declared or stated" 3 -> 39 and "guessed" 232 -> 212, with 9 more
  proofs in all. The gain is narrow: 14 of the 16 results that became trivial are `codecs.x(..)[0]` in the modules of
  `encodings`. Stubs also cost proofs: 9 obligations that B proved under the guess "a text, bytes or tuple, which no
  call can change" are unknown now, because the value is declared a list or a `dict`, and a declared list's length or
  a declared map's key is not guessed.
- **Annotations** matter where the code has them. On the typed test half 36 of the 76 proved or moved obligations
  rest on one, and the share proved without a guess goes from 3.4% to 8.5%. 10 reads by a text key are proved
  because the map is a `TypedDict` with that key required. On the library sample they move 5 results, and cost 4.
- **Maps that nothing changes: 0 results** on both samples. The rule is sound and tested, and the samples have almost
  no map that meets it and is read by a key that is known.
- **Loop templates: 0 of 131** obligations tried on the library sample, 0 of 67 on the typed test half. They prove
  facts in the tests' own programs; in the samples, the loops that fail need a fact about a length that the loop's
  own calls may change, or about a value of unknown type, and no template gives that.
- **Borrowed proofs: 8 obligations in 3 functions** of the library sample (40 donors found in 312 lookups against a
  bank of 118 accepted proofs from the development half), all under guessed assumptions; 0 on the typed test half and
  on both development halves. The search cost 1.9 s in all (median 4 ms), AnTT 0.1 s for the 8 proofs.
- **Suggestions: not used.** No model was called. `survey/ask.py` wrote 30 questions (of 92 candidates) from the
  development halves to `scratch/c/ask.json`: per function the goal, what is known on the way, the loops, and the
  source lines. Answers go into `scratch/c/suggestions.json` in the form that the file describes.
- **Time:** 250 s for the library sample against B's 514 s; with every lever off the same code gives B's counts
  again in 152 s of checking (B: 469 s).
- **Most obligations stay unknown** (412 of 608, and 238 of 330). The largest reasons are as before: an item by a text
  key of a container of unknown type (92), the result of a call (86), an attribute or its length (68). A declared
  `dict[str, Any]` does not say that a key is there, so declared types cannot settle the largest group.

**Tests.** Each new kind of fact is run against CPython (`tests/ctests.py`): programs with true annotations and stubs,
with claims that are wrong on purpose (the result must then rest on `declared` or `stub`, which excuses it; with a true
claim nothing may be wrong), `TypedDict` keys with deletion, module flags, maps that are changed in each way the rule
forbids, each on-demand step with its settling step, borrowed proofs with a forged donor, the text form of loop
facts, the budgets, and 2,400 runs of random programs with annotated parameters (796 obligations proved, 382 of them
on a claim, 43 excused by a wrong claim, none wrong). 16 faults are planted for the new rules, among them: an
`Optional` result taken as never none; the first overload taken whatever the arguments; a version guard ignored; a
changed map taken as constant; a deleted key that comes back; a borrowed proof accepted without AnTT; a template or
suggested fact that counts before it is proved; a suggested type with no assumption; over a budget reported as
unknown. The suite finds all of them (54 faults with A's and B's, 0 missed) and passes with nothing planted.

**Not built, or built and of no use so far:**

- the boundary check for a stub (designed above), so every stub result rests on the stub;
- preconditions on a map's keys moved to the caller, and keys of maps in attributes: the largest group of unknowns;
- lengths from declarations (a `list[T]` says nothing of its length), `Sequence`, `Mapping`, `Literal`, generics;
- declared types and frozen maps in the lock file: the lock's gateways do not cover them, so `pyport/lock.py`
  checks as in milestone B;
- floats: a divisor that a stub says is a float is unknown ("the divisor is a float");
- proofs for only what the entry points reach, and graph search (the rest of 11.2);
- a persistent bank: it is a file that a run is given, not part of the index of milestone 0;
- templates and maps that nothing changes are built and tested, and moved nothing on either sample.

### 11.6 Milestone D: what a function asks of its callers (built; measured below)

Up to C a declared parameter type was a claim that nothing looked at, and a condition on the arguments was "moved to
the caller" as a sentence in the callee's result that no caller ever saw. D makes both a matter between the function
and each call of it that the project resolves (the second half of `shared/project.py`, "the border", switched on by
the adapter; it is in that file and not one of its own because the command-line tool is built from a fixed list of
modules, `cli/app/info.py`, which this milestone was not to change; `pyport/project.py`
says how a call's arguments meet the parameters and who calls a unit).

**Two new kinds of obligation, both at a place in the caller.** Neither is in `tree.OBLIGATIONS`: no error of the
language marks where one fails (the failure comes later, in the callee or after the return), so no adapter needs an
entry for them, and a function that is checked alone has none.

| Kind | Where | What must hold |
|---|---|---|
| `type` | at a resolved call, one for each parameter of the callee with a declared type | the argument has that type |
| `type` | at each `return` of a function with a declared result, and at the end of its body if that can be reached | the value has the declared result type |
| `requires` | at a resolved call, one for each requirement in the callee's interface | the requirement, with the call's arguments in place of the parameters, in the state of the call |

**Has a value a declared type?** (`project.fits`.) The answer comes from what `check.py` holds of the value on that
path, and it is one of three:

- **yes**, under the value's own tags: its kind is the declared kind (a bool where an int is declared; an int or bool
  where a float is, which is safe because nothing is proved from the kind float); none where the declaration allows
  none; a tuple whose items each fit; an instance whose own declared class is the declared class; a value that
  itself carries a declaration which is within the declared type (then under that declaration's tags). A length that
  is part of the type (a tuple of unknown shape where `tuple[Any, Any]` is declared) is a goal `length = 2`. A key
  that a `TypedDict` requires must be a key that the checker holds of the map;
- **no**, a mismatch that is certain on that path: none where the declaration does not allow it, a value that is
  declared `X | None` where `X` is declared, another kind, a tuple of another length;
- **not known**: the value's type is not known (the commonest case: an argument that is an unannotated parameter of
  the caller), the items of a list are declared and nothing declares the value's items, the class is not known.

Only "yes" gives the site goals. "No" and "not known" make it stuck, so the result is `unknown` with the reason, the
first marked "a mismatch". **Nothing is accepted because it could not be decided.** An argument behind `*` or `**`, a
parameter that the call leaves to a default which is no constant, and a receiver are "not seen here", and stuck.

**What is trusted for a type obligation.** A "yes" is turned into goals for AnTT exactly as a key of a map has been
since milestone B: the kind that `check.py` holds of the value is a hypothesis of the path, the goal is that same
proposition, and AnTT admits `P -> P` (lengths are arithmetic goals from the path's hypotheses). So AnTT is the judge
of the step from hypotheses to goal, and **the content is `check.py`'s kind facts**, which section 12 already lists as
trusted and unproved ("that each hypothesis really holds on its path"). `project.fits` and `project.within` (is one
declared type inside another) are new trusted code of the same standing: a mistake there is a wrong hypothesis. They
are in the table of section 12, and the random programs watch every argument and returned value in CPython against
its annotation.

**Requirements.** Since milestone A an obligation whose goal speaks of nothing but the arguments as they are at entry
(`xs[i]`: `-len(xs) <= i < len(xs)`; a divisor: `!= 0`) is `moved`, with the condition and an example. D makes the
condition a `Req` in the callee's **interface**: `Project.requirements(fn)` is the set of conditions of fn's moved
sites, over the parameters by position (the number that parameter i is, its length at entry), worked out by the same
check and the same plan as fn's own results. The hash that a caller's key holds of a callee (`Project.contract`: the
interface, the requirements, the declared parameter types) covers it, so a changed requirement makes the callers'
results stale, though the callee's result is the same. A moved result whose condition is not in the unit's interface
is taken back to `unknown`: a caller would never hear of it.

A requirement is about **entry**. `i += 1` before `xs[i]` gives `i + 1 < len(xs)`; `xs.pop()` first gives
`i < len(xs) - 1`; a call of unknown code first gives a new length that is no entry value, and nothing is moved.

**Keys of maps.** `d[k]` where `d` is a parameter needs `k in d`. This was the largest group of unknowns in C ("a map
may lack the key", "an item by a text: the container's type is not known"). The requirement `("key", d, k)` is stated
if (1) `d` is the object that the parameter held at entry, (2) nothing that may remove a key has run since: the
pseudo-key `ENTRY` of the map is set at entry and is dropped by exactly the code that drops a key fact (a deletion, a
method that removes, unknown code that can reach the map, a loop that does one of these, a deletion under a name
that may be the same map), and (3) the key is a constant, or the value that another parameter had at entry. For
a container of unknown type it rests on the guess that the container is a map, as a read of a known key always did.
At the call the requirement is met by a key fact of the argument: a key of a literal display, a preceding `k in d`
on the path, a store `d[k] = v` with no call in between that can reach the map, a required key of a `TypedDict`. If
the argument is itself a parameter of the caller that still has its entry keys, the requirement is moved on.

A module-level map that nothing changes (`mapkeys.py`) does NOT help at a call: a map that is passed to a function
is, by that rule, no longer one that nothing changes. A requirement over a key that is neither constant nor a
parameter (`d[k.lower()]`), over an attribute (`self.d[k]`), or after an `is None` test of an Optional parameter
(the narrowed value is a new one) is not moved.

**Chains and cycles.** A caller that cannot prove a requirement from its own path may move it on, if the goal then
speaks of the caller's own arguments at entry. Each move adds one to the requirement's depth, and past
`project.CHAIN = 3` moves it is not moved again: the site is `unknown` ("moved through 3 callers already"). The
requirements of a cycle of calls are worked out together: every call inside the cycle is charged like any other,
each round with the requirements of the round before, until a round changes nothing (at most `CHAIN + 2` rounds;
a cycle that has not settled by then moves nothing). **A requirement is never a
hypothesis**, not at entry and not inside the cycle, so no circle can prove it: `g` moving a condition to `h` and
`h` moving it back leaves two sites that are `moved`, and none that is `proved`. Whether a moved site is safe is a
statement about every call: `project.Ledger.met` says yes only if every call that the project shows was `proved`
to meet the requirement, there is at least one, and the unit is not open (below). "Moved on" is not "met".

**Entry points.** A requirement of a function that no resolved call in the project reaches is reported apart, as
*required of callers outside*: it is a precondition in the interface, for whoever calls from outside.

**When a declared type is more than a claim: `checked`.** A result lists `declared` for a parameter's annotation that
its proof used. `Ledger.upgrade` replaces that by an assumption of the class `checked` if (1) the type obligation for
that parameter was proved at **every** call of the unit that the project resolves, (2) there is at least one, (3) the
unit is not **open**, and (4) the type is one that a check at entry settles (not the items of a list, set or map, or
the keys of a map: other holders can change those after the call). The same for a result's declaration that a
caller's proof used: every return of the callee was proved to give the declared type. The new assumption carries what
those proofs rest on, and the stated assumption (`closed`) that the project shows every call. Which declaration a
proof rests on is tracked by where the declaration stands (the tag of a parameter's or a call result's claim is
marked with its origin), never by its text: two declarations can read the same, and if a proof also rests on an
unmarked claim with the same text, nothing is upgraded.

A unit is **open** if any place in the project's text that has its name (a name, an attribute, a text constant that
is the name) is something else than a call that is resolved to it: the function passed as a value, stored, called as
a method of a receiver that is not known, named in top-level code or a decorator; also a decorated function, a method
of a class with a base, a special method, a module with `globals()`, `eval` or a star import, and a name that more
than 40 units use (they are not all read). A call by a computed name is not seen; that is the `closed` assumption.

**The grades.** `checked` is a fourth standing, inside the grade `declared`, and deliberately not in `none`: code
outside the project can still call the function with anything, and "the project shows every call" is an assumption.
`assume.grade` is unchanged in its three values (`checked` counts as `declared`); `assume.standing` tells
`checked` (no bare `declared` or `stub` left, at least one `checked`) from `declared`. Nothing is upgraded in
silence: the text of the assumption says how many calls or returns proved it. The index and the CLI check single
functions with no project and never produce it.

**What stays as it was.** A function checked alone (the CLI, the index, the Java, Go and C adapters, whose projects
do not say how arguments are bound) has no new sites, no marked tags, and the same results. No node of the tree and
no hash of a tree changed (`shared/tree.py`, `shared/hashing.py`, `pyport/loose.py` and `pyport/lang.py` are
untouched). The harnesses of the Java, Go and C adapters print, with the seeds of their milestones, what they
printed on the commit before this milestone, number for number but for the seconds. One change does reach them: the
fault that is described below (a value bound to a name that a nested function reads) is fixed in `check.py`, for
every language. In a Python project a function that is refuted by an input of its declared types keeps `refuted`; its
condition is still in the interface and still charged at the calls.

**A fault in the checker as it was, found by the extended random programs.** A nested function sees the *name*
that it reads, so a value that is bound to that name after the function was made is as reachable from it as the
value that was there then:

```python
def f():
    xs = [0]
    def g(): xs.clear()
    keep(g)              # g is given away
    xs = [1, 2]          # a new list, under the name that g reads
    unknown()            # may call g
    return xs[1]         # was `proved`; it can fail
```

Milestones A to C let only the value that the name held when `g` was made escape. Now every local name that a nested
function made so far reads is remembered (`Run.seen_by`), and a value stored under such a name escapes, as a value
stored under a module-level name does. Two planted cases in `tests/looser.py` hold it; the base code proves both.
The generator of C could make this shape; its 300 programs did not happen to, and D's changes to the generator gave
other programs. (Those also gave a `while` loop whose `continue` skipped the count of turns and so never ended: the
watched program now counts a turn at a `continue` too.)

**Measured.** The full tables are in [survey/SAMPLE-D.txt](survey/SAMPLE-D.txt): one run each on the frozen library
sample and on the test half of the typed sample, neither redrawn, with the code frozen after the tests had passed.
Tuning used the development halves only. The obligations of C are counted as before; the obligations at the border
are counted apart, because they are sites in the callers and at the returns and not among the sites of the samples.

| The frozen library sample (300 functions, 868 sites) | C | D |
|---|---|---|
| sites without an obligation | 134 | 134 |
| obligations | 734 | 734 |
| every proved obligation | 298 | 299 |
| - with no assumption | 47 | 47 |
| - only declared or stated assumptions | 39 | 39 |
| - with a guessed assumption | 212 | 213 |
| the obligations that are not trivial or repeated | 608 | 608 |
| - proved | 172 (28.3%) | 173 (28.5%) |
| - proved with no guessed assumption | 24 (3.9%) | 24 (3.9%) |
| - moved to the caller | 21 | 36 |
| - refuted | 0 | 0 |
| - unknown | 412 | 396 |
| - not tried | 3 | 3 |
| type obligations for arguments, at calls | | 73: 45 proved, 28 unknown |
| type obligations for returned values | | 21: 16 proved, 5 unknown |
| obligations for what a callee asks, at calls in the sampled functions | | 6: 2 proved, 3 moved on, 1 unknown |
| requirements that the sampled functions state | | 38, of 26 functions (index 19, key of a map 16, shift 2, divisor 1) |
| - required of callers outside (no call in the project) | | 29 |
| - callers not followed (more than 40 units use the name) | | 3 |
| - with calls in the project | | 6, at 26 calls: 0 proved, 5 moved on, 21 unknown |
| - met at every call, with every call shown | | 0 |
| declared parameter types of the sampled functions | | 172: 92 with no call in the project, 64 not followed, 16 with calls |
| - proved at every call, every call shown (checked) | | 7 |
| results that list a `checked` declaration | | 3 sites; none on checked declarations only |
| seconds for the 300 functions (wall, with reading the library) | 250 | 609, on a busy machine: not comparable |
| - of them for the callers' checks | | 120 |
| the slowest function, seconds | 11.4 | 18.4 |

| The typed sample, test half (150 functions, 432 sites) | C | D |
|---|---|---|
| sites without an obligation | 63 | 64 |
| obligations | 369 | 368 |
| every proved obligation | 108 | 108 |
| - with no assumption | 13 | 13 |
| - only declared or stated assumptions | 29 | 29 |
| - with a guessed assumption | 66 | 66 |
| the obligations that are not trivial or repeated | 330 | 329 |
| - proved | 69 (20.9%) | 69 (21.0%) |
| - proved with no guessed assumption | 28 (8.5%) | 28 (8.5%) |
| - moved to the caller | 7 | 9 |
| - unknown | 238 | 235 |
| - not tried | 16 | 16 |
| type obligations for arguments, at calls | | 126: 79 proved, 47 unknown |
| type obligations for returned values | | 143: 102 proved, 41 unknown |
| obligations for what a callee asks, at calls in the sampled functions | | 4: 1 proved, 3 unknown |
| requirements that the sampled functions state | | 8, of 7 functions (index 6, key of a map 2) |
| - required of callers outside | | 5 |
| - callers not followed | | 1 |
| - with calls in the project | | 2, at 4 calls: 0 proved, 1 moved on, 3 unknown |
| declared parameter types of the sampled functions | | 201: 123 with no call in the project, 38 not followed, 40 with calls |
| - proved at every call, every call shown (checked) | | 9 |
| results that list a `checked` declaration | | 2 sites; none on checked declarations only |
| seconds for the 150 functions (wall) | 167 | 551, on a busy machine: not comparable |
| - of them for the callers' checks | | 214 |

**What this says, plainly.**

- *The key reads from parameters.* C left 37 reads `d['key']` of a parameter's map unknown on the library sample.
  15 are now `moved`, 1 is `proved` (the same key read twice on one path), and 21 are still unknown: 14 in one
  function that hands the map to unknown code before it reads it, 5 where the name is bound to a call's result
  first, 2 after calls of unknown code. 11 of the 15 are in one function. **They moved to nobody that the project
  shows:** no function with a key requirement on this sample has a call that the project resolves. Each is now a
  stated precondition, `'fill' in match`, for callers outside. None was discharged at a call.
- *Requirements in general.* Of the 38 on the library sample, 29 are required of callers outside. The 6 with calls
  have 26 calls, and **none of the 26 was proved to meet the requirement**: 5 moved it on, 21 are unknown (the
  argument is an item of a container, the result of a call, a length that a loop changes). So no moved obligation of
  the samples became safe through its callers. What D gives on real code today is the statement, the charge at each
  call and the honest count, not more proved obligations: 1 more on the library sample, 0 on the typed one.
- *Declared types.* About two in three type obligations are proved (61/94 on the library sample, 181/269 on the
  typed half); the unknown ones are mostly arguments whose type nothing declares. Most declared parameters of the
  sampled functions (156 of 172, 161 of 201) have no call that is followed, so they stay claims; 7 and 9 count as
  checked. No result ends on checked declarations alone, because a caller's proof that an argument has the type
  rests on the caller's own declarations, which are listed with it: the claim moves outward to the project's entry
  points, where it is a claim about callers outside. That is the correct reading of an annotated library, and it
  means the grade `declared` of C's results does not improve on these samples.
- *What got worse.* No site of either sample went from proved or moved to anything weaker. The time: the wall
  seconds more than doubled, on a machine that was busier with other work during D's runs than during C's, and with
  each function checked up to three times and its callers checked besides. The two causes were not separated;
  back to back on 12 random programs the project check took 0.8 s of CPU against C's 0.6 s.
- *Wrong reasons.* 4 type obligations are reported as "a mismatch". 1 is an Optional value passed where its payload
  is declared. 3 are `logger_warning(.., __name__)`: the Python adapter reads `__name__` as a builtin name, whose kind
  is "other", so the reason is the checker's mistake. The result is `unknown` either way. `pyport/loose.py` was not
  to be changed in this milestone (the hashes of trees depend on it).
- *One guess that reads oddly.* `self[uri]` in a method is `moved` under the listed guess "self: a map", as C already
  moved `self[0]` under the guess that the receiver is a sequence. The receiver is an instance of its class; the
  guess is listed, and the result is of the guessed grade.

**Tests** (`tests/dtests.py`, `tests/ctests.py`). "Requirements and types at calls" is 96 cases: 51 planted programs, each first shown to
fail in CPython, in which the last obligation of the named units must not be settled and no named unit may count a
declaration as `checked` (a callee that changes its parameter before the read; a key that a call may delete; a key
deleted under another name; an Optional argument; an argument of unknown type; keyword arguments, defaults and
`*`; a call in another module; a pair of functions that hand a requirement round; a function that is also passed
as a value, stored, reached through `globals()` or by its name as a text, called by top-level code, or a method
called on an unknown receiver; a body whose end is reached; a list whose items change after the call), 19 programs
that must be
proved or checked, and checks of what is moved and to whom, of the grades, and of the hashes: a changed requirement
or a changed declared type of a callee changes the caller's key, and the exact hash of no tree changes.

The random programs with declarations (`ctests.typed_programs`, the "declared" run) now define 13 annotated helpers
that ask something of their callers, call them from the generated function, plan every one of them as a unit of the
project, and watch each call and each return in CPython. In 2,400 runs of 300 programs: 2,191 obligations of the
generated functions, 1,291 proved, none wrong; 325 requirement obligations at calls (227 proved, 33 moved on), 611
type obligations for arguments (426 proved), 4,500 for returns (3,600 proved); 704 runs made a charged call and 1,023
crossed a typed border; 364 runs failed inside a callee at a site that is moved, and in 231 of them the call that was
to blame had itself moved the requirement on (in the others the call's own site was unknown); 258 runs gave an
argument or a result that is not of its declared type, each at a site that is not proved; 2,971 results counted a
declaration as checked, none in a run that gave the parameter something else. The guarantee is the old one, across
calls: no settled site fails in a run in which its assumptions hold.

15 faults are planted for the new rules (`tests/loosefaults.py`), and the suite finds each: 

| Planted fault | Caught by |
|---|---|
| a key is asked of the callers though the callee may have removed it | facts across functions, declared types, requirements and types at calls |
| the keys that a parameter's map had at entry survive unknown code | facts across functions, requirements and types at calls |
| an Optional value is accepted where its value is declared | requirements and types at calls |
| an argument of unknown type is accepted | random programs (declared), requirements and types at calls |
| only the calls in the callee's own module are counted | requirements and types at calls |
| a call inside a cycle of calls is not charged | requirements and types at calls |
| a requirement that a caller moves on counts as met | requirements and types at calls |
| a unit counts as closed though a use of it is no resolved call | requirements and types at calls |
| one proved call is enough for a declaration to count as checked | requirements and types at calls |
| arguments by keyword are bound by position | requirements and types at calls |
| the end of a body is no return | requirements and types at calls |
| a caller's key leaves out what the callee asks | requirements and types at calls |
| a declaration counts as checked though another that reads the same is used | requirements and types at calls |
| the items of a list count as checked for good at the call | requirements and types at calls |
| a value bound to a name after a nested function was made stays the function's own (the fault above) | forget |

Most of them are caught by the planted cases only. In a run with a fault the random programs are 40, not 300, and at
that size they caught one of the fifteen: they are a second line, and not a strong one at this size.

**The whole of it on the final code:** `./run_tests.sh` (8,432 cases), `--faults` (18 faults, 0 missed), `--loose`
(30,466 cases, 0 failed, 757 s on the busy machine; C's took about 8 minutes on a quiet one), `--loose --faults` in
three parts (69 faults with A's, B's and C's, 23 in each part, 0 missed; 2,467 s, 2,207 s and 1,542 s on the busy
machine, where C's parts took about 18 minutes each on a quiet one), `antt/check.sh --no-cache` (419 declarations admitted, 0 not), `index/run.py test`,
`cli/build.py` (the pinned sample hash holds), the hash check of the stored index (16,876 records, all the same), and
the harnesses of the Java, Go and C adapters with the seeds of their milestones (0 disagreements each).

**Not built:**

- `checked` in the lock file. The lock records the new obligations of each function and its contract, but a
  function's stored result never depends on its callers' results, so it lists `declared`;
- run-time checks at the border where a call is not proved (the insertion pass that B and C also left unbuilt);
- requirements over attributes (`self.d[k]`), over keys that are computed, and after a test of an Optional parameter;
- a module-level map that nothing changes as an argument (see above), and keys of maps in attributes;
- items of lists at a call: a list display's items are not tracked, so `f([1, 2])` where `list[int]` is declared is
  unknown unless the value is itself declared `list[int]`;
- subclasses at a call (an instance of a subclass where the base is declared is "not known"), protocols, generics;
- the other adapters: Java, Go and C declare every type and their compilers check the calls, so only `requires`
  would be new there; their projects do not bind arguments yet;
- an upgrade through more than one level of callers' callers in `survey/measure.py` (the ledger does it when it is
  given every unit, as the tests do).

### 11.2 Proofs on demand (the steps are built in milestone C, 11.5; entry points and graph search are not)

- Prove only what the requested entry points reach.
- **Cheapest method first:** a trivial check, then `omega` or `grind`, then an LLM's suggestion, which AnTT still checks.
  Each step has a time limit, and the result records which step settled it.
- **"Not tried" is a result of its own.** It differs from "unknown", which means that the steps were tried and failed.
- **The order comes from measurements.** The times of section 9.6 are the first. Something not measured is shown as not
  measured: never an invented cost or likelihood.
- Plain graph search first. A larger index of what reaches what waits until that search has been measured and found too
  slow.

### 11.3 Objects

Types for attributes and for `self`. The survey says that nothing else opens as much. **A first part is built** in
milestone B (11.1, "the receiver and its attributes"): kinds of attributes by their syntax, constant lengths of tuples
and texts, and `self.f()` resolved, all resting on `closed`. **Not built:** types of attributes that need more than the
syntax of the values (a value from a call, a parameter without a declared kind), lengths of lists held in attributes,
`__slots__`, dataclass fields as a source of their own (they are read as class-level annotations only if they have a
literal default), properties, and objects other than the receiver (`b.x` where `b` is an argument of a known class).

## 12. What is trusted, and what is not proved

| Trusted | Why, and what stands against it |
|---|---|
| Python's `ast` and `tokenize` | they define what the source says |
| `front.py`: that the core means what the Python code means | **not proved.** Compared with CPython on samples, corners and random programs |
| `loose.py`, `shared/check.py`: that every obligation is found, and that each hypothesis really holds on its path | **not proved, and the largest risk here.** AnTT checks that the goal follows from the hypotheses, not that they are the right ones. Stands against it: random programs run in CPython with every obligation watched, planted calls, planted faults |
| `lang.py`: types of builtins and methods | axioms, compared with CPython on random arguments |
| `evaluate.py` and `Eval.antt`: that the model is Python | **not proved**, and it can't be, since Python has no formal meaning to prove it against. Both are compared with CPython. The two are written separately and are not proved equal |
| `check.py`: no type error can arise in a checked core | tested; not proved in AnTT |
| `emit_antt.py`: core to AnTT text | tested through the runs that it writes. It drops names |
| AnTT's kernel, with its native numbers | `"native-extensions": ["nat"]`: what these compute is trusted |
| SHA-256 | no collisions |
| `shared/project.py`: that an interface says only what check.py held at every return, and that a call result is new only where no return gave away its object | **not proved.** Interfaces take constants and kinds from check.py's state, never the helper's opinion, so they add no proof obligation; what stands against a mistake: the project random programs and planted cases run in CPython, planted faults |
| `pyport/project.py`: that a resolved call reaches the unit that it names, that the open names are all found, and that a class's attribute facts see every assignment in the project | **not proved.** Read from the syntax; tested with planted cases that rebind, patch, decorate, subclass and set from outside, each run in CPython |
| `pyport/declared.py`: that an annotation or a stub is read as the type that it names, never as a narrower one | **not proved.** Whatever has no exact kind in the checker is read as nothing. `Mapping` and `MutableMapping` are read as maps: only what the protocol promises is used. Tested with claims that are true, claims that are wrong on purpose (the result must then list the claim), overloads, optionals, version guards, and random programs run in CPython |
| The stubs of typeshed, and the annotations in the code | **claims, never facts.** Each result that uses one lists it (`stub`, `declared`), and the reports count such results apart from those with no assumption |
| `pyport/mapkeys.py`: that a module-level map is changed nowhere in the project | **not proved.** By syntax, and strict; rests on `closed` and `name`. Tested with 25 ways to change such a map, each run in CPython. A map reached by a computed name (`getattr`, `vars()`) is not seen: that is what `closed` says |
| `shared/demand.py`, `borrow.py`, `templates.py`, `formulas.py` | **not trusted for a result.** They only choose what AnTT is asked. Trusted of them: that a result is recorded only with AnTT's yes for every theorem, and that the goals of a loop fact (it holds before the loop, a turn keeps it) are stated for every candidate, wherever it came from. Planted faults stand against both |
| `shared/check.py`, records and references (13.1): that a fact about a field is dropped by every store that may write it | **not proved.** The rule is `State.written`, in one place. Stands against it: random Go and C programs with two pointers to one struct, run in the real language with every obligation watched; the planted fault "alias facts kept" (the rule removed) must show as a proved obligation that failed |
| A reference that comes from outside a function (Go, C) | it is nil, or it points to a live record of its type: a C pointer that dangles, points into another object or was cast from another type is outside the claim, and so is Go's `unsafe`. A callee keeps no pointer to a caller's local beyond the call (C; Go's are collected). Lifetimes on the heap are not modelled |
| `goport/gosrc/dump.go`: that go/types' resolution of a method call and of a call into another package is the unit that runs | go/types is Go's own checker; an interface method call is never resolved, it is refused by name |
| `shared/project.py`, the border: that a value which `fits` says has a declared type has it (`fits`, `within`), that a requirement states the callee's condition over the right parameters and is put to the call with the right arguments, and that the entry keys of a parameter's map are dropped wherever a key can be lost | **not proved.** New trusted code of the same standing as `check.py`'s hypotheses: a "yes" of `fits` becomes a hypothesis that AnTT only passes on (`P -> P`). An answer of "not known" is never a yes. Stands against a mistake: 51 planted cases run in CPython, random programs in which every argument and returned value is compared with its annotation and every call of a function with a requirement is followed, 15 planted faults |
| `pyport/project.py`: that the arguments of a call are matched to the parameters as Python binds them (`bind`), and that a unit which is not **open** is called nowhere in the project but at the calls that are listed (`callers`) | **not proved.** By syntax: every place that names the unit must be a call resolved to it. A call by a computed name is not seen, and that is listed as `closed` wherever a declaration counts as `checked`. Tested with keywords, defaults, stars, callbacks, stored functions, `globals()`, other modules, unknown receivers, subclasses |
| `shared/project.py`, `Ledger`: that `checked` is given only where every call, or every return, was proved | **not proved.** It reads results that AnTT accepted and adds none; planted faults (one proved call is enough; a moved requirement counts as met; another module's calls are not counted; an open unit counts as closed) stand against it |
| Assumptions about the program | no monkeypatching that the project does not show, no other threads, arguments of exactly the annotated type. Milestone B adds stated ones that each result lists: a receiver is an instance of its class (`self`), the project shows every place that sets an attribute or replaces a method (`closed`), another library runs as its source reads (`library`) |

Nothing here is a proof about Python code as CPython runs it, and no Rattle code has been written in this part.

## 13. A new language adapter

The checking core, `forget`, the obligations, the proofs and the results are in `shared/`, which imports no adapter and
no language's parser. Python is the first adapter; `javaport/`, `goport/` and `cport/` followed, each with a README
that states its subset and its rules.

**An adapter supplies:**

| What | For Python |
|---|---|
| source to the checking tree. What it can't express becomes `Unknown`, with the reason and the names that it may bind; it never rejects | `loose.py` |
| a `Language`: name, version, and each rule below, stated. None has a default | `lang.py` |
| the kinds and signatures of its builtins and methods, the trusted list | `lang.py` |
| the names of the errors that a failed obligation raises | `lang.py` |
| optional: inputs that break an obligation, from its own evaluator | `refute.py` |
| optional, for editing a file in place: source to core to source, byte for byte | `front.py`, `layout.py` |
| for a project: the units (functions, methods) by qualified name, every call that it can resolve as a `Call` node with what the resolution rests on, and nothing resolved where a name may be rebound | `project.py` |
| for a project: a method's receiver and the facts of its class's attributes (`Function.me`), or none | `project.py`, `Classes` |
| for a project: each module's top-level code that does more than define names, its open names, and its import policy | `project.py`, `lock.py` |
| optional: what the language's declarations say, as `Function.claims`: the declared types (`shared/types.py`) of parameters, of call results and of members of classes, each with the assumption that it is (written in the code, or a claim from outside) | `declared.py` |
| optional: module-level constants that nothing changes, with what that rests on | `mapkeys.py` |

**Rules that differ between languages** are parameters or separate nodes:

| Rule | Python | Other values |
|---|---|---|
| integers | unbounded | fixed width that wraps, or that traps |
| index | from the end if negative | from the start only |
| division | the operators `floordiv` and `floormod` | `truncdiv` and `truncmod`, which are named and refused |
| `%` on a text | formats | no such rule |
| a bool is an int | yes | no |

Only Python's values are implemented. All others raise `Unsupported`, and so does an operator that the core doesn't know.
The name and version of the language are fields of every key, so results never cross between languages.

### 13.1 Records and references (structs and pointers; used by Go and C)

Four nodes of `shared/tree.py` and one kind of obligation. No older node changed, so no older hash did.

| Node | Meaning |
|---|---|
| `Record(type, fields, items)` | a new record with these fields; nothing else refers to it yet. `fields` is `(name, alias class)` each |
| `Field(e, name, cls, kind)` | the field `name` of the record that `e` is. An expression and a target. `cls` is the alias class of the place, `kind` what it holds (a kind of the checker, `ref` for a reference that may be nil, `record` for a struct inside this one) |
| `Ref(e)` | the reference to the record `e` (`&x`): the same record, by another name |
| `NonNil(e)` | `e`, a reference that MUST point to a record: the obligation of kind `nil`. Its value is the record |
| `Const(None)` | nil / NULL; references are compared by identity with `Cmp` `same` / `notsame` |

**A struct is a value, and the adapter says so.** The checker and the evaluators copy nothing by themselves: where the
language copies a struct (assignment, argument, result), the adapter writes a new `Record` of the fields read. Where the
language writes into a struct that others can see (a variable whose address is taken, `*p = v`, a struct inside a
struct), the adapter writes one store per field. A variable that is no struct and whose address is taken is a record of
one field, a box.

**The obligation `nil`.** Following a nil pointer is a panic in Go and undefined behaviour in C; both are the
obligation `NonNil`, with the address of a reference as a number in the checker's arithmetic (0 for nil only, so
`p != nil` on a path is the hypothesis `address != 0`). A language that leaves `nil` out of `Language.errors` never
gets the node. Python, Java and Kotlin leave it out: Java's null stays what it was (`Attr` on an unknown object,
`NullPointerException` among the exceptions, no obligation).

**The aliasing rule** (`State.written`, the one place):

- A store to a field of alias class `c`, through the reference `r`, drops what is known of every field of class `c`
  (or of class `?`) of every other record, unless one of the two records was **made in this function and never given
  away**. Other fields of the record `r` itself are kept.
- Given away (`State.escape`): passed to a call, stored in a field, a list or a module-level name, or joined with
  another reference at the end of an `if` or at the top of a loop (one name for two records: from there on neither is
  known to be apart from the other). A reference that arrives as a parameter, as a call's result or from a field read
  was never the function's own.
- A store into an item of a list drops every field fact of every record that was given away (a pointer to an `int`
  may point into an array), and so does `append`. A call drops them too (`State.forget`); the fields of a record that
  was never given away survive a call.
- Different classes never alias. The classes are the adapter's, and must follow its language: Go's are the underlying
  types (a `*int64` may point at any `int64` field), C's follow the effective-type rule with every character type in
  class `?`.

**How this differs from Java's objects.** Java has no struct values and no address of a local, so `Attr` needs no
copy and no box; its field facts are dropped by name on every store to a field of that name (no classes of types, no
"made here" exception across calls), and a null dereference is an exception that the evaluator raises, not an
obligation. `Field` is not `Attr` with more fields: it is a new node, because `Attr`'s hash text may not change.

**Acceptance test for an adapter:**

1. Source to tree to source gives the same tree in the language's own parser, and the same core tree. Byte-identical text
   is asked only of an adapter that edits files in place.
2. Its meaning is tested against the real language: random programs run there with every obligation watched, and no
   proved one may fail.
3. The trusted list agrees with the real language on generated and edge inputs.
4. Planted faults in each rule of the adapter are caught.
5. Each parameter is stated, and the shared part is unchanged or its change is tested for all languages.

**What still has Python in the shared part:** the AnTT library is named `pyport`, and `Core.antt` and `Eval.antt` name
Python's errors and hold its division. The porting core `core.py`, `index.py` and `lock.py` live in the adapter's package,
with Python's error and type names in the core's nodes, and `lock.py` reads Python source. They move when a second
language needs them. From milestone B: `shared/project.py` and `shared/hashing.py` read no language, but the shape of
`Function.me` (a receiver and its attributes) is modelled on Python's `self`; a language without methods leaves it empty.
The import policy (`assumed`, `boundary`, `verified`) is language-neutral in meaning but lives in `pyport/project.py`,
and the gateway's parts other than the hash (which names are open, what top-level code does more than define names) are
worked out by the adapter. The lock file's module section is written by `pyport/lock.py`. From milestone C: the classes
of assumption, the grades, the declared types, the steps of a proof on demand, the bank of borrowed proofs, the loop
templates and the text form of loop facts are in `shared/` and read no language. `shared/formulas.py` writes `len(x)`
for a length, which is Python's spelling; the measuring scripts and the similarity of functions (`index/features.py`,
called from `survey/measure.py`) are Python's.

## 14. From any language to MIR (the direction; mostly not built)

**Goal.** One type system for many languages, independent of Rust's syntax. A language brings its AST and an adapter
(section 13). The core tree is the meeting point, and Rattle's MIR is where the strongest checks already exist.

**Two judges, one tree.** Today's checker states obligations over the core tree, and AnTT judges them. The other way emits
the core tree as Rattle, whose compiler makes MIR and whose verifier judges that. `compile/README.md` has measured the second
way on a small corpus: the two agreed on everything tried, and the second costs minutes per crate. So the first stays
the everyday check, and MIR is the second opinion and the way to native code. Rattle's MIR is reached through its compiler. We
do not write MIR ourselves, because then our writer would have to be trusted too.

| Rattle gives | What another language needs for it | State |
|---|---|---|
| No division by zero, reads outside a list, or overflow where that is an error | the adapter's rules for integers and lists | built for Python, Java, Kotlin, Go and C, within their subsets |
| Contracts (`requires`, `ensures`) | a place to write them that the language ignores; callers charged with them | preconditions are inferred and charged to callers; no syntax for writing them |
| Null and variants told apart | declared types, or a check on every path | nil for Go and C records; the rest open |
| One owner, no use after free | C and C++: owner annotations or inference. Collected languages have no use after free to rule out | open |
| No two writers at once | which references may name the same object, and which cross threads | open, and the hardest: Java, Go and Python let any reference be shared |
| Machine code that does what the MIR says | the emitted Rattle, on a target whose backend is proved | x86-64 Linux upstream; on a Mac it is tested, not proved |

**Why "most of" and not "all of".** Rust gets ownership from rules that its programs must follow. Programs in the other
languages did not follow them, so the checker must infer ownership, ask for an annotation, or say `unknown`. It must never
guess in silence. Reflection, dynamic loading and `unsafe` code stay `unknown`.

**Trust.** A verdict on MIR is about the emitted Rattle. That it means the same as the source rests on the adapter and on
`compile/emit.py`. Both are tested against the language's own runtime, and neither is proved.

**Order.** (1) The verifier path for C, Java and Go, as `compile/README.md` recommends. (2) A Rust adapter: its rules are nearest
to Rattle's, so it shows how much the core tree lacks for ownership. (3) Places, moves and borrows as nodes of the core tree,
empty for languages without them, so that today's hashes do not change. (4) C++ and C#: Clang and Roslyn give their trees.

**Rattle comes from GitHub.** `tools/rattle.json` pins `punnerud/rattle-mpe`, Rattle for Apple silicon, by commit, and AnTT's
binaries by hash, so no local build is needed.

## 15. Rattle types with conditions, and the rule of cover

Built for Go first; `shared/refine.py` holds the parts that belong to no language.

- **`Meets`**: a value of a type with a condition is made here. An obligation of kind `type`.
- **`Known`**: a value is read from a place that has such a type. Its condition is an assumption (`declared`), which holds because
  every place that makes one was checked.
- **`Never`**: no run may reach this place. An obligation of kind `panic`; the proof is that the facts on the path contradict
  each other.

**The rule of cover** (`shared/cover.py`, one for all languages). A function that has a Rattle type, and every function of its package that it calls, is covered as a whole:
each obligation must be shown with nothing moved to the caller, code that the adapter cannot read is an error, and so is a call
that leaves what is covered. Go's packages are built one at a time, so a call into another package rests on what that package
says at the declaration (a Rattle type in the signature, or `//rattle:safe`), and its own build checks that. The list of standard
library functions that never panic is trusted, as is every `//rattle:trust`.

**A gap in the adapter must not be a gap in the check.** `goport/gosrc/types.go` lists, from go/types alone, every place where Go
can make a value of such a type. What the lowering has no obligation for is reported and not passed over.

**Merging.** What was checked of a declaration on one side holds in the merge if its text, whether it is covered, and the
interface of everything it reads are the same there. The rest is checked again in the merged code. A side is taken to be free of
errors of its own. The rule is written twice: in Python (`verdicts` in `cli/app/gomerge.py`), and in Rattle in
[mergekernel/](mergekernel/README.md), where it is proved to give exactly the answer that this paragraph describes, for any number of
declarations. If the Rattle program is given (`RTCHECK_MERGE_KERNEL`) both must agree. The proof is about the rule: that the
reader found every read, and the check of the rest, are tested and not proved.

**Python** (`pyport/strict.py`, `cli/app/pytypes.py`). Python can raise at almost any expression, so a covered function is read by a
second, strict reader that knows the type of every expression from the annotations and refuses what is not on its list. An
independent walk by Python's scopes lists every use of a typed function: a use that cannot be followed is an error.

**Java** (`javaport/jcover.py`, `cli/app/jtypes.py`) gets every name and type from javac, which compiles all given files together.
**Kotlin** (`javaport/kmust.py`, `kmodel.py`, `cli/app/ktypes.py`) has the parser only: names are looked up in the given files, and one
that could mean two things is refused. Both take values from outside the files as they come: reflection and other JVM code can
make a forbidden one.

For the next language, the adapter must give the same three nodes and an independent list of the places that make a value.
