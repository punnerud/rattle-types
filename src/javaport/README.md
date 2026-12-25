# javaport: Java and Kotlin adapters for rattle-types

This folder reads Java and Kotlin source, prints it back, lowers functions to the checking tree in `shared/tree.py`,
and tests that lowering against the real JVM. Everything here only parses the corpora (the JDK's `src.zip` and the
Kotlin stdlib sources); nothing from them is ever run. Only small generated programs and the samples run, on the JVM.

The new rules that Java and Kotlin need in `shared/` are not applied here. They are in `shared-changes.patch`, with
the reasons in `NOTES.md`.

## What is here

| File | What it does |
|---|---|
| `jvm/TreeDump.java` | javac Tree API to JSON, one JVM per batch of files. Positions, literal values (floats as raw bits), and the internal flags the public API hides (enum constant, varargs, compact record constructor, `var`). Parse only. |
| `jvm/AttrDump.java` | The same tree after javac's own attribution (`JavacTask.analyze`), all files of a project in one task: the static type of every expression, the symbol of every name, call and `new` (owner, name, erased signature, static, private, final, abstract), compile-time constants, and what javac added to the source. The header records javac's version. |
| `resolve.py` | Runs `AttrDump`, names the units (`Class:method(erased parameter types)`), and decides which calls have one target. `resolve.Project` is the adapter of `shared/project.py`. |
| `resolve_check.py` | The call programs through `shared/check.py` with the callees' interfaces, held against the evaluator; and a check that attribution leaves the parse tree as it was. |
| `jvm/KtDump.java`, `ktdump.py` | Kotlin PSI (kotlin-compiler 2.5.0) to JSON. Whitespace and comments are dropped. |
| `jvm/Runner.java` | A long-lived JVM that calls compiled methods with JSON arguments and reports the value or the exception. |
| `jvm_run.py` | Compiles the Java tools with JDK 21 and runs the dumper under javac 21 or 27. |
| `jprint.py`, `jround.py` | Java printer and round trip: source, tree, printed, reparsed, same tree. |
| `ktprint.py`, `ktround.py` | The same for Kotlin. The printer works at the token level. |
| `rules.py` | The language rules for Java and Kotlin (DESIGN §13), each stated, and the `Language` values. |
| `jlower.py`, `klower.py` | Lowering to the checking tree. Anything it cannot say becomes `Unknown` with a reason. Java has two: `Attributed`, from javac's attributed tree, and `Lowering`, from the syntax alone (used for a file that javac reports an error in, and by the round trip and parser-version checks). |
| `proposed.py` | The new `Wrap` node, the new operators, and `needs_shared()`, which lists the new rules a function uses. |
| `evaluate.py` | A reference evaluator for the checking tree with Java semantics: calls of units, objects with identity, fields, null receivers. It records each obligation it meets and whether it held. |
| `harness.py` | Runs edge cases and random programs both in the evaluator and on the JVM (Java and Kotlin), and compares them. For Java also programs of several classes with calls between units and objects (`java-calls`). |
| `coverage.py` | Lowering coverage on a corpus: Unknown share, top reasons, what needs the shared change. |
| `jversion.py` | Parser-version check: javac 21 against javac 27, and a Kotlin 2.5.0 baseline. |
| `samples/`, `crosscheck.py` | 20 functions with the same meaning in Python, Java and Kotlin, plus 5 that deliberately differ. |
| `faults.py`, `planted.py` | 19 planted faults, and which check catches each one. |
| `patchtest.py` | Runs the lowering through a copy of the repository with `shared-changes.patch` applied. |

## Measured numbers

All numbers are from 20 and 21 December 2026, on javac 21.0.2, javac 27.0.1 and kotlin-compiler 2.5.0 (language
version 2.5). The Java column of "Lowering coverage" and the Java reasons below it are the state before attribution
(the syntax-only lowering, which `coverage java --syntax` still gives, with the same numbers); the section
"Attribution and call resolution" has the state now.

**Round trip.** Java, java.base from JDK 21's `src.zip`: 3,082 of 3,082 files and 52,195 of 52,195 methods give the
same tree after printing and reparsing (80 s). Kotlin stdlib sources: 400 of 400 files and 8,934 of 8,934 functions.
All Kotlin source jars of the compiler: 1,351 files and 23,266 functions, all the same.

**Lowering coverage.**

| | Java (java.base) | Kotlin (stdlib) |
|---|---|---|
| functions with a body | 47,830 | 6,811 |
| share of nodes that are Unknown | 8.8 % | 12.8 % |
| functions with no Unknown | 13,122 | 1,418 |
| of those, checkable by `shared/` as it is | 11,697 | 1,257 |
| functions that need the shared change | 7,823 | 1,437 |
| lowering crashes | 0 | 0 |

Top Unknown reasons, Java: a call of a method of the same class (39,698), a static call to another class (21,177),
`new` of an object (18,020), `==` on a value of unknown type (7,148), comparisons, adds and subs on unknown types,
stores into other expressions, object arrays, floating point (1,017). Kotlin: a function call (8,218), comparisons of
unknown type (1,554), arithmetic on unknown types, `++` inside expressions, named or spread arguments, `when` as a value.
Almost all of it comes from one thing: there is no type attribution or project resolution yet.

Needs the shared change (count of nodes): Java `Wrap` 35,553, index from the start 19,592, `truncdiv` 522, `truncmod` 329.
Kotlin: index 2,068, `Wrap` 861, `truncdiv` 33, `truncmod` 9.

**Attribution and call resolution** (21 December 2026). javac itself attributes the sources (`jvm/AttrDump.java`:
`JavacTask.analyze` on all 3,081 files of java.base in one task, 49 s, javac 21.0.2, recorded in the header of every
dump), and the lowering reads javac's types and symbols instead of guessing from the syntax. One file (a javadoc
snippet whose class name is taken twice) has an error and is lowered from its syntax alone. java.base, before and after:

| | before: syntax only | after: attributed |
|---|---|---|
| methods with a body | 47,830 | 47,830 |
| nodes of the checking trees | 1,209,239 | 1,303,480 |
| Unknown nodes | 106,692 (8.8 %) | 69,027 (5.3 %) |
| methods with no Unknown | 13,122 | 23,382 |
| of those, checkable (no Unknown, no Wrap, no truncating division, no index) | 11,697 | 19,868 |
| calls resolved to one unit (`Call` nodes) | 0 | 99,018: 77,933 methods, 17,480 `new`, 3,605 `this(..)` / `super(..)` |
| calls with a receiver written as `Method` nodes, which no count took as Unknown | 67,683 | 38 (the one file without attribution) |
| lowering crashes | 0 | 0 |

The "before" column is the run of 20 December; the syntax-only path of the code as it is now gives the same counts and
the same ranking. Before, a call `o.m(..)` was a `Method` node: as unknown as an Unknown, but in no count. Now such a
call is either resolved or an Unknown with its reason, so the 13,122 methods of "before" include methods whose only
unknown parts were such calls, and the two columns are not the same measure: the new one is stricter.

Top Unknown reasons now: a virtual call that a subclass may override (26,481), a call of an interface or abstract
method (20,342), a static field of another class, whose first read may run that class's initializer (9,780), object
arrays (1,126), floating point (1,106 and 495 literals), `synchronized` (942), a field of an enclosing instance (915),
`instanceof` with a pattern (831), boxing (698), an assignment inside an expression (640), switch fall-through (606),
`new` of an anonymous class (561), a call on an enclosing instance (501), labeled statements (392), unboxing (361).
The four reasons that led before (a method of the same class 39,698, a static method of another class 21,177, `new`
18,020, `==` on an unknown type 7,148) are gone: each such site is now a `Call`, a `same` / `eq` comparison, or one of
the named refusals.

What is resolved, and what is not (`resolve.py` has the table, `faults.py` checks it on fixed snippets):

| Resolved to one unit, as a `Call` | Never resolved: Unknown, with this reason |
|---|---|
| a static method (javac's overload) | a virtual call that a subclass may override |
| a private instance method | a call of an interface or abstract method |
| a final method, or a method of a final class (also records, and enums without constant bodies) | a call on an enclosing instance (`Outer.this`), or through a qualified `this` / `super` |
| an inherited method called on a receiver whose static type is a final class: javac's own lookup of the implementation | a static method called through an expression; a signature-polymorphic call |
| `super.m(..)` (not virtual) | `new` of an anonymous, local or inner class |
| `this(..)` and `super(..)` in a constructor, on `this`; `super()` of `java.lang.Object` is nothing | a constructor call with hidden arguments (an enum's, an inner class's) |
| `new C(..)` of a top-level or static nested class: the unit `C:<new>(..)` | a call that javac did not resolve |

Also from javac's types: the width of every operand (so promotion, `Wrap` and narrowing); compile-time constants
(`Integer.MAX_VALUE`, any `static final int` with a constant value) as the constant, which is what javac compiles;
`==` on two primitives as `eq`, on two references or against `null` as `same` (the tree's identity test). Refused by
name: `==` with a String or boxed operand other than against null (the answer depends on interning and the box
cache), every boxing and unboxing, string concatenation with a char or boolean, a static field of a class that is
neither the method's own nor a superclass of it. `String.length()` and `charAt` are `len` and `Item` as before; every
other String method is an ordinary call of a final class.

Objects, as far as is exact: `this` is the first parameter of an instance method. A field is `Attr(object,
"Class.name")`, named by the class that declares it, and a read or store runs no code. A constructor is a unit on
`this` whose tree is what javac puts into it: the `super(..)` call, the field initializers in source order, the body.
`new C(..)` calls the unit `C:<new>(..)`, which allocates, stores the default of every field of `C` and its
superclasses, and calls the constructor. No fact about a field is claimed anywhere and no alias is tracked: the
checker treats a field as it treats any attribute, and only the evaluator, which has real object identity, runs them.
What is left: facts about fields (final fields of a simple class, which would need no assumption), virtual calls
when every subclass is in view, inner classes and enclosing instances, anonymous and local classes, records' implicit
constructors (an Unknown in the constructor), instance initializer blocks that declare locals, static fields of other
classes, object arrays.

Attribution and the parse tree (`resolve_check --trees`): with what attribution adds taken away, 2,215 of the 3,081
files have the tree that the parser alone gives. In the other 866 javac itself has written something in, and the
check lists every such place, not only the first of a file: `value =` in an annotation with one argument (2,130), the
inferred type of a `var` local or loop variable (678) and of a lambda parameter (930), the supertype of an anonymous
class (763), and the implicit `static` / `public` / `final` flags of a type nested in an interface, or of a nested
enum or record (139). No statement and no expression differs.

**Calls on the JVM** (`harness.py`, `java-calls`). 300 programs of several classes with 12 inputs each: static calls
with overloads (int, long, char and short arguments, two arguments, variable arity), private static helpers that call
each other, a final class with final and plain fields, field initializers, a superclass constructor and `this(..)`,
private and final instance methods, field reads and stores through aliases, receivers that may be null, reference `==`
on objects, arrays and null, constants of another class, and in 35 programs a virtual call on an object whose class
the input chooses. Of 3,600 runs, 3,180 agree with the JVM (1,667 with a value, the others with the same exception:
493 divisions by zero, 1,028 indexes, 4 null receivers), and 420 stop in the evaluator at the virtual call, which is
the only allowed place and reason: no run disagrees and none stops elsewhere. The lowered units hold 3,245 static
calls, 166 private static, 51 private instance, 241 final, 916 `new`, 616 constructor calls on `this`, 4,659 field
reads and stores and 147 reference comparisons. The old programs (3,753 runs) are now lowered from the attributed
tree too: all agree, and none of their 341 trees differs from the syntax-only lowering.

**Calls through the shared checker** (`resolve_check.py`): the same 300 programs, each unit checked by
`shared/check.py` with the interfaces of what it calls (`shared/project.py`, unchanged). 1,253 sites in the 346 units
that were asked: 473 proved, 232 moved to the caller, 548 unknown; of 1,509 obligations that failed in the 3,600 runs
(in the entry or in any unit below it) none was at a proved site, and 369 were at a moved one. 4,055 of 4,291 call
sites have a callee whose interface says something (an int, an object, nothing returned). 0 checker crashes.

**JVM harness.** 300 random programs with 12 inputs each, plus 153 edge-case runs (MIN_VALUE / -1, shifts by 32 and
64, `>>>` on negatives, char and byte wrap, division and remainder signs, store order, and others). Java: 3,753 of 3,753
runs agree with the evaluator. Kotlin: 3,753 of 3,753. The evaluator met 10,749 obligations; 2,347 failed in some run
(731 divisors, 1,616 indexes), and each of those failures matched an exception on the JVM.

**Parser versions.** javac 27 (with `--release 21` and with its default 27) against javac 21, on java.base: 52,195
methods in each, 0 parse errors, 0 lowering crashes. The raw tree differs for 441 methods, all in one place: javac 27
gives a new `VAR_TYPE` node for `var` where javac 21 gives null. The checking tree differs for 0 methods. Kotlin has
only 2.5.0 installed, so it is a baseline (6,811 functions, 0 crashes), with nothing to compare against.

**Cross-check (20 same-meaning and 5 different functions).** CPython and the JVM give the same outputs for all 20
same-meaning functions, and Java and Kotlin agree on all 25. The trees, compared by `shared/hashing`:

- Python and Java are equal exactly for 5 (index_of_max, clamp, gcd, max3, contains). They are equal for 19 once the
  width (`Wrap`) and `+=` against `x = x + ...` are erased. digit_sum differs because Python `//` is floor division and
  Java `/` truncates.
- Java and Kotlin are equal exactly for 18 of 20. gcd and digit_sum differ because the Kotlin versions copy a parameter
  into a local.
- The result keys (which include the language) differ for all of them, as they should.
- The 5 different functions: d_divide, d_remainder and d_shift still differ after erasure. d_multiply is equal after
  erasure but not exactly (overflow). d_last has the same tree in all three but a different result key (index -1 is
  the last item in Python and an exception on the JVM).

**Planted faults.** 19 planted, 19 caught, and the clean run has no complaints in any of its 7 checks. Caught by the
harness: floor for trunc, unbounded ints, unmasked shift count, `>>>` as `>>`, a missing narrowing on `op=`, char as
signed, Kotlin `..` as `until`, `downTo` stopping early, negative index from the end, and Python's store order. Caught
by the rules check: a Kotlin `T?` parameter treated as non-null. Caught by the round trips: the Java printer dropping
casts, and the Kotlin printer dropping `as`. The six in attribution and resolution, each caught by the call programs
on the JVM (60 programs, 6 inputs each): a virtual call resolved as if final (14 of 360 runs disagree; also caught by
the table check on fixed snippets), an `int` call result taken as `long` (13), reference `==` taken as value equality
(23; also the table check), the wrong overload (20), a constructor without the field initializers (50), a new object
without the defaults of its fields (57).

**The shared patch.** `shared-changes.patch` (reasons in `NOTES.md`) applies to milestone C (c5c637d)
with no offsets or fuzz. With it, Python's `tests/run.py --loose` gives exactly the same results as without it: all
30,325 cases pass and every count is equal. Java and Kotlin through the patched checker (`patchtest`, the same 300
programs × 12 inputs plus edge cases, every obligation watched in the evaluator):

| | sites | proved | moved | unknown | obligations failed in runs | proved but failed |
|---|---|---|---|---|---|---|
| Java | 3,364 | 848 | 761 | 1,755 | 2,347 | 0 |
| Kotlin | 3,364 | 1,149 | 695 | 1,520 | 2,347 | 0 |

On 300 java.base methods that have a site: 291 sites proved, 43 moved and 553 unknown, with 0 crashes (median 0.013 s,
95th percentile 1.7 s per method). The top reasons for unknown: a value that a loop changes (149), nothing known about
an argument or its length (138), the result of a call (106).

**AnTT as the judge** (`anttcheck.py`, `anttjudge.py`; 21 December 2026, kernel build `src-3634ee2a….bid-89b52ef3…`).
Every function goes through `shared/demand.py` as a Python function does in `survey/measure.py`: each planned proof
becomes theorem text, and a site is proved or moved only if AnTT's kernel admitted every theorem it rests on. The
helper's opinion is its first plan. Random programs are the harness's 300 with 12 inputs (seed 1), its edge cases
and 8 probes aimed at the new nodes; each run is made in the evaluator and on the real JVM, and counts only if the
two agree. The real code is a seeded sample of 300 java.base methods and 300 Kotlin stdlib functions that have a
site; it is never run. `shared/` was at 101164f (`check.py` 24a101d9…, `prove.py` 044ab78d…), `jlower.py` 512b8322….

| | functions | sites | proved by AnTT | moved | unknown | not tried | helper: proved / moved / unknown | disagreements |
|---|---|---|---|---|---|---|---|---|
| Java, random programs | 349 | 3,375 | 854 | 762 | 1,759 | 0 | 855 / 762 / 1,758 | 1 |
| Kotlin, random programs | 349 | 3,375 | 1,156 | 696 | 1,523 | 0 | 1,156 / 696 / 1,523 | 1 |
| Java, java.base | 300 | 893 | 291 | 43 | 553 | 6 | 291 / 43 / 553 | 0 |
| Kotlin, stdlib | 300 | 468 | 53 | 58 | 357 | 0 | 53 / 58 / 357 | 0 |

Of the proved sites of the random programs 452 are trivial in each language (no unknown in the goal). The 6 not tried
are the sites of 3 java.base methods over the checker's budget. Of the sampled real functions 86 (Java, 147 sites:
28 proved, 30 moved, 89 unknown) and 64 (Kotlin, 69 sites: 3 / 36 / 30) are lowered with no Unknown node; a sample of
only such functions (`--whole`, run on the earlier `jlower.py` a2fd5236…) gave 300 Java methods with 676 sites (113 /
172 / 391) and 104 Kotlin functions with 204 sites (36 / 38 / 130), with no disagreement. In Kotlin one site counts
both ways: the helper's first plan had no proof and the template step found one that AnTT admitted.

- **The safety net.** Java: 3,786 runs, all agree with the JVM; 211 sites that AnTT admitted were reached, 1,510
  times; none failed. Kotlin: 3,786 runs, all agree; 214 sites, 1,517 times; none failed. 2,353 obligations failed in
  the runs of each language, all at sites that were moved or unknown.
- **The one disagreement** is the same site in both languages (`p232`, a divisor), with two refused theorems. It is a
  fault of the theorem text in `shared/prove.py`, not of a new node, and Python has it too. Reduced:
  `if ((a & 0) != 0) return c / Math.floorMod(b, a);` (Python: `if a & 0: return c // (b % a)`). The path cannot be
  taken, so the helper plans a proof. The text names `remainder-positive (b) (a) (omega floors)`, whose inner proof
  must show `0 < a`; the helper found that with the bounds of `a & 0`, which the inner `omega` is not given. AnTT
  admits the theorem once the inner proof has `and-mask`, and also with no `remainder-positive` at all.
- **A fault of the planner, found on the way** (AnTT is never asked, so it is no disagreement): after a `Wrap` the two
  paths "does not fit" are kept even where the guards rule them out, and the goal there is about a fresh number that
  shares nothing with the hypotheses that contradict each other, so the helper finds no proof.
  `if (a >= 0 && a < 100) { int[] t = new int[200]; return t[a + 1]; }` is unknown. Sites that are unknown only on
  such paths, by the helper's own count: 456 of 1,759 (Java) and 470 of 1,523 (Kotlin) in the random programs, 1 and
  3 in the real code.
- **Planted faults** (`anttcheck faults`: 40 programs with 6 inputs, seed 2, the edge cases and the probes; nothing
  planted: 0 disagreements, 0 failures). 4 of 4 caught in each language. A fault in what the checker says of a node
  gives true theorems about a wrong model: AnTT admits them, and only the runs catch it.

  | Fault | Where | Caught by |
  |---|---|---|
  | Wrap: a value one above the range is taken to fit | `check.Run.wrap` | a run on the JVM (`q_wrapfit`, 2^31) |
  | index from the start: `0 <= i` left out of the goal | `check.Run.index` | a run on the JVM (`q_indexlow`, -1; 12 failures) |
  | truncating `/` and `%` given the terms of floor division | `check.Run.arith` | a run on the JVM (`q_truncrem`, -1 % 4; 4 failures) |
  | Wrap: the text says `z <= hi + 1` where the planner knows `z <= hi` | `prove.theorem` | AnTT refused (2 theorems, `q_wraptop`, `q_chartop`) |

- **Cost.** Batching is used: the theorems of all functions are gathered and sent 300 to a run; a theorem refused
  among others is asked again alone (4 times, never with another verdict). Java: 4 runs of AnTT, 3.2 s for 515
  theorems, 0.009 s a function. Kotlin: 5 runs, 5.5 s for 809 theorems, 0.016 s a function. With a run for each
  function (`--batch 0`): 155 runs and 64.2 s (Java), 185 runs and 73.4 s (Kotlin), a median of 0.4 s for a function
  that needs a run; the results of all 3,375 sites are the same in both ways. The checker is the cost, not AnTT: 198 s
  (Java) and 275 s (Kotlin) for lowering and three passes of the checker over the 349 functions. These times are
  from the first pass; a later pass under a fan limit took about three times as long and gave the same counts.
- **`scratch/anttjvm/shared-fix.patch`** (not applied; tested in a copy of `shared/`) holds a fix for each of the two
  faults. With both in, AnTT refuses nothing and no admitted site fails in a run; proved sites go from 854 to 852
  (Java) and 1,156 to 1,170 (Kotlin) in the random programs, and from 291 to 256 (Java) and 53 to 56 (Kotlin) in the
  real code. The loss in java.base is 35 sites in four large methods of `MethodHandleImpl`, so the `Wrap` hunk should
  not be taken as it is; the patch file says what is known.

```sh
taskpolicy -b python3 -m javaport.anttcheck programs --lang java,kotlin --programs 300 --runs 12 --seed 1   # --batch 0: no batching
taskpolicy -b python3 -m javaport.anttcheck corpus --lang java,kotlin --corpus 300                         # --whole --files 1500
taskpolicy -b python3 -m javaport.anttcheck faults --lang java,kotlin
taskpolicy -b python3 -I scratch/anttjvm/run_fixed.py javaport.anttcheck programs --tag fixed-programs-LANG  # the patched copy
```

## What is trusted, and what is not

Trusted, because it was measured against javac or the JVM: the round trips, the lowering of integer arithmetic, shifts,
casts, char and byte, array indexing and store order, the loop forms covered by the harness, and the fact that javac 27
gives the same checking trees as javac 21 on java.base (for the syntax-only lowering). From attribution: that a
resolved call runs the unit it names, the width of a call's result, the order of a receiver, its arguments and the
null check, constructors with field initializers and defaults, field reads and stores through aliases, and reference
`==`, in the program shapes that `java-calls` makes.

Trusted without a test of its own: javac's attribution (types, symbols, constants, the FINAL flag, its lookup of the
implementation in a final class). The adapter reads it and never second-guesses it.

Not trusted yet:

- "Proved" in `patchtest` is only the opinion of the Python helper in `shared/`. AnTT was not run.
- Java arrays and objects may be null, so their parameters get no kind and most proofs about them need assumptions.
  Null is not an obligation in `shared/`, so a null dereference is never reported.
- There are no bounds on parameters or array lengths, so many division and index sites stay "unknown".
- The prover has no lemmas for `truncdiv` and `truncmod` yet.
- The harness covers only the program shapes its generator makes. Code shapes outside them (labeled loops, switch
  fall-through, try/finally with exits) are lowered to Unknown rather than tested.
- Of the attributed lowering, no run on the JVM covers: strings (their calls, `+`), `super.m(..)`, an inherited method
  on a receiver of a final class, interfaces, static fields that change, exceptions thrown through a call, and
  recursion. The refusals (boxing, String `==`, enclosing instances, anonymous classes) are checked only for being
  refused, on fixed snippets.
- Class initialization is not modelled. A `Call` forgets everything, which covers the initializer that a static call
  or a `new` may run; a read of a static field of another class is refused for that reason; a read of one of the
  method's own class or of a superclass runs none.
- Attribution was run on javac 21 only. `AttrDump` also ran under javac 27 on one small file and gave the same
  checking trees; java.base was not attributed with javac 27.
- The Kotlin printer works on tokens. It proves the tree is complete but does not print readable Kotlin.

## Not done

- Virtual calls: resolving one when every subclass of the project is in view (Python's `closed`), and interfaces.
- Facts about fields, enclosing instances, anonymous, local and inner classes, records' implicit constructors.
- Lock file and gateways for Java: `shared/project.py` gives the interfaces and their hashes; nothing writes them.
- Type attribution for Kotlin (the main source of its Unknown).
- Floating point, strings beyond length and index, boxing, generics, lambdas, exceptions as values.
- The parser version in the reuse key, and other Kotlin compiler versions to compare against.
- Checking moved preconditions in `patchtest`.

## How to run it

From the repository root, with Python 3 (standard library only), JDK 21, and Kotlin 2.5.0 at the path in `ktdump.py`.
Heavy commands should run one at a time under `taskpolicy -b`. Everything is written under `scratch/javaport/`.

```sh
# Corpus for Java (once): java.base from JDK 21's src.zip
mkdir -p scratch/javaport/corpus/jdk21
unzip -q "$(/usr/libexec/java_home -v 21)/lib/src.zip" 'java.base/*' -d scratch/javaport/corpus/jdk21

python3 -m javaport.jround                       # Java round trip  (--faults cut_casts to plant the fault)
python3 -m javaport.ktround                      # Kotlin round trip (--all for every source jar, --fault ...)
python3 -m javaport.coverage java                # or: kotlin; java --syntax: without attribution, as before
python3 -m javaport.harness --programs 300 --runs 12 --seed 1     # java, kotlin, java-calls (--calls 300)
python3 -m javaport.resolve_check --programs 300 --runs 12        # the call programs through shared/check.py
python3 -m javaport.resolve_check --trees        # attribution leaves the parse tree of java.base as it was
python3 -m javaport.jversion java                # javac 21 against 27; "kotlin" for the baseline
python3 -m javaport.crosscheck
python3 -m javaport.faults

# Against a copy of the repository with the shared patch applied:
rsync -a --exclude scratch --exclude .git --exclude javaport ./ scratch/javaport/patched/
(cd scratch/javaport/patched && patch -p1 < ../../../javaport/shared-changes.patch \
  && PYTHONPATH=.:../../.. python3 -m javaport.patchtest --programs 300 --runs 12 --corpus 300)
```

The JVMs run with `-Xmx2g -XX:ActiveProcessorCount=2 -Djava.io.tmpdir=/Volumes/StorSSD/cache/jvm-tmp`; the one that
attributes java.base with `-Xmx3g`. The Kotlin
compiler runs in-process with its home folder in `scratch/javaport/kt/home`, so nothing is written to the home folder.
