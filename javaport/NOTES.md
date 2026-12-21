# Notes for the coordinator: the change to `shared/` that Java and Kotlin need

`javaport/shared-changes.patch` changes `shared/tree.py` and `shared/check.py`, adds one field to
`pyport/lang.py` (`division="floor"`, since `Language` has no defaults), and updates the one border check in
`tests/looser.py` that listed the rules now implemented. Apply it after milestone B with
`patch -p1 < javaport/shared-changes.patch` (or `git apply`) at the root of the repository. It was rebased onto
milestone C (commit c5c637d) and applies to it with no offsets or fuzz; the changed lines are the same as in the
earlier versions made against milestone B. All the changes are small and local.

## What it changes, and why

| Change | Why | Python affected? |
|---|---|---|
| `tree.Wrap(bits, signed, e)`, a new node | Java and Kotlin integers are fixed width and wrap. `Op` stays unbounded in every language. The adapter puts a `Wrap` wherever a result may leave its width (`+ - *`, `/`, unary minus, `abs`, `<<`, `>>>`, narrowing casts, `x op= e`). A width is then a node of its own, not a mode of `Op`, which is DESIGN §2's rule ("every choice that differs between languages has a name of its own") | no: Python never writes one |
| `Language.ints` may be `"wrap"` | it says "this adapter writes Wrap nodes". `trap` (overflow raises) stays refused: `Math.addExact` and its kin are Unknown | no |
| `Language.index` may be `"from_start"` | the index obligation is then `0 <= i < len`, not `-len <= i < len` (one line in `Run.index`) | no: `from_end` is unchanged |
| `Language.bool_is_int` may be `False` | Java and Kotlin booleans are no numbers. The checker never used the flag beyond `check()`, and the adapters never write arithmetic on booleans | no |
| `Language.errors[kind]` may be `None` | the kind never fails in this language. For `shift`: the adapter masks the count (`bitand(n, 31)`), so there is no obligation, and `Run.shift` states none | no: Python names ValueError |
| `Language.division`, a new field: `floor` or `trunc` | which division the language's own `/` and `%` are. `truncdiv` and `truncmod` are refused (Unsupported) unless it is `trunc`, so Python still refuses them, as the border check demands ("a truncating division is taken for another one") | one field in `PYTHON`: `division="floor"` |
| the border check in `tests/looser.py` | it listed `index="from_start"` and `bool_is_int=False` as rules that must be refused. They are implemented now, so the list has `index="from_middle"` and `division="round"` in their place; the truncdiv check for Python stays | test only |
| `truncdiv`, `truncmod` join `tree.DIVISIONS` | `/` and `%` on Java and Kotlin ints. Their obligation is the same as floordiv's (divisor != 0, through `Run.divide`). Their value is a fresh number: there is no lemma for them yet (`Run.arith` returns None), so nothing is claimed about the quotient | no |
| `Run.wrap`: what a `Wrap` means to the checker | if `e` is a constant, the wrapped constant. Else the path splits in three: `lo <= e <= hi`, where the result IS `e` (so `xs[i - 1]` after `1 <= i` keeps its proof); `e < lo`; and `e > hi`. In the last two the result is a fresh number in `[lo, hi]` | no |

## What it does not do (next steps)

- **Bounds of parameters and lengths.** A Java `int` parameter lies in `[-2^31, 2^31)`, and an array is at most `2^31 - 1`
  long. Shared does not know either, so the path "`i + 1` overflowed" stays open even after `i < xs.length`. That is
  sound, only weaker: such an index is unknown, never proved. Two ways out: (a) the adapter puts
  `x = Wrap(32, x)` at entry for each int parameter, which gives the bound through `Run.wrap`; (b) a `Language` field
  for the largest length. Neither is in the patch.
- **Lemmas for truncdiv and truncmod** in AnTT (as `antt/src/Floor.antt` has for floor). Until then `(lo + hi) / 2` is a
  fresh number, and an index by it is unknown. Java code that wants a proof today can use `Math.floorDiv`, which is
  `floordiv`.
- **`null` as an obligation.** A dereference of null throws NullPointerException. That is not one of
  `OBLIGATIONS`, so it is no site. Java reference parameters get no declared kind, because one may be null (see the
  lowering). That is sound but weak.
- **Hashes and keys.** The Language name and version are in every key already. The parser version is in the
  adapter's own records (jversion.py), not in shared's `reuse_key`. That key should take an `extra` with the parser.

## How it was tested

All of it was run in copies of the repository under `scratch/javaport/`: `base` without the patch and `patched` with it.

- **Python unchanged:** `tests/run.py --loose` ran in both copies of milestone C (c5c637d). Both pass all 30,325
  cases, with 0 checks failed, and every counted result is the same. Only the timings differ. The outputs are in
  `scratch/javaport/head/loose-base.txt` and `loose-patched.txt`.
- **Java and Kotlin through the patched checker:** `javaport/patchtest.py` takes random programs and edge cases. Each
  is lowered and checked by the patched shared, and run in the reference evaluator with every obligation watched. The
  harness holds that evaluator against the JVM on the same programs. No obligation that the helper calls proved may
  fail in a run. The numbers are in the javaport README.

# Attribution and call resolution (21 December 2026): no change to `shared/` was needed

`javaport/resolve.py`, `jvm/AttrDump.java` and the `Attributed` lowering in `jlower.py` use only what `shared/` has
already: `tree.Call` (a call of one unit, by its name), `shared/project.py` (interfaces, worked out from the bottom up;
`resolve.Project` is its adapter, with a class as the module), `tree.Attr` for a field, `same` / `notsame` for
reference equality, and the `claim` of an `Unknown` or `Call` for what javac's static type says of a result. So there
is no `shared-changes-2.patch`. `javaport/resolve_check.py` runs the call programs through `shared/check.py` with the
callees' interfaces and holds every "proved" against the evaluator's runs, in every unit.

## What Java does differently from Python's project layer, and where it is stated

| | Python (`pyport/project.py`) | Java (`javaport/resolve.py`) |
|---|---|---|
| who resolves | the adapter, from the text: a name bound once, an import followed | javac: the symbol on the call. The adapter only reads it |
| what it rests on | `closed` (no subclass outside the project replaces it), `library` | nothing of its own: a static, private or final method, a constructor, or a receiver of a final class cannot be replaced. What stays assumed is that the classes that run are the sources that were read |
| a method that a subclass may replace | resolved under `closed`, if the project shows the whole family | never resolved: Unknown, "virtual call ..". Seeing every subclass of the project would allow Python's rule; it is not done |
| the unit | `module:Class.method` | `Class:method(erased parameter types)`, so overloads are separate units, and the class is the module |
| the receiver | `Function.me`, with facts of the class's attributes | `this` is the first parameter; `Function.me` is left empty, and no fact about a field is claimed |
| `new C(..)` | not resolved | a Call of the unit `C:<new>(..)`, which the adapter writes: allocate, default every field, call `C:<init>(..)` on it, return it |

## What would need `shared/`, and is not proposed as a patch

- **Allocation has no node.** The one place where the tree cannot say what Java does is "a new object of class C, no
  fields yet". It is an `Unknown` named `allocation: a new object of C`, with the claim "an object of C" and no
  assumption, kept inside the `<new>` unit so that no caller holds an Unknown for it. A node `New(cls)` in
  `shared/tree.py` would make the `<new>` units free of Unknown. Nothing is wrong without it: the checker forgets what
  it must, and the evaluator runs the named Unknown.
- **Field facts.** `shared/check.py` keeps facts of attributes only for the receiver (`Function.me["attrs"]`), under
  Python's `closed`. Java could give exact ones without any assumption for a final field of a class whose every
  constructor stores a constant kind into it. Not built: no fact about a field is claimed today, so nothing is
  approximated, and aliasing is not a question.
- **The width of a parameter or of a call's result.** A claim says "an int", not "within 32 bits". As before (see
  above), bounds of parameters are not in shared.
- **`null`** is still no obligation (see above). The evaluator and the JVM agree on NullPointerException for a null
  receiver and a field of null, but no site reports it.
- **A static field of another class** is refused because its first read may run that class's static initializer. An
  effect "may run the initializer of C, once" in shared would let these reads through.
- **The reuse key** has no place for the attribution's version (javac 21.0.2). It is in the adapter's records: the
  header of every dump, the output of `coverage.py`, `harness.py` (`attribution`) and `resolve_check.py`.
