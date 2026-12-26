# rattle-types

<p align="center">
<img src="src/art/logo.svg" alt="rattle-types: one type system, many languages" width="420">
</p>

**One type system for 29 languages.** Say in a comment what a number may be. The tool shows that the function never divides by zero, reads
outside a list or overflows, before the program runs.

```python
# rattle: (total: 0 <= self <= 1000000, seats: 1 <= self <= 500) -> int
def each(total, seats):
    return total // seats
```

That is all: one comment in the file you already have. The same line works in Go, Java, C++, TypeScript, SQL and the rest. A name helps when a
type is used more than once, in the file or, for the whole project, in `rattle.types`:

```
# rattle:type Seats = 1 <= self <= 500        in a file, for that file

type Money = 0 <= self <= 1000000             in rattle.types, for all
strict src/money/**
```

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/art/pipeline.svg">
  <img src="src/art/pipeline-light.svg" alt="From source to AST to the shared Rattle types tree to proof, in Python, Java and C, beside the bytecode of each">
</picture>

Each language has its own parser. From there on all languages share one small tree, with the language's own rules written into it, and one prover.
Rattle types makes no bytecode: your program is built as before, and nothing is added at run time.

## What it covers

In a function with a rattle line, and in all that it calls:

| Covered | Python | Java | C |
|---|---|---|---|
| division or `%` by 0 | yes | yes | yes |
| reading or writing outside a list or array | yes | yes | yes, with `[int; n]` in the line |
| a value outside its type, also from a caller | yes | yes | yes |
| numbers too large for the language | no upper end | followed as they go round | overflow is a problem |

Everyday forms are read too: short functions (`=>`), methods with `self`, and in most of the languages values put into a text (f-strings,
templates, `$"…"`, `+`), where a division inside is checked like any other.

**Not covered:** whether the result is the one you meant, loops that never end, running out of memory or stack, two threads changing the same
thing, and what a text holds, decimals and most objects. Code that the tool cannot read, in a covered function, is an error and not a silent pass.

## Install

```sh
brew install punnerud/rattle-types/rattle-types                       # Mac and Linux
pipx install git+https://github.com/punnerud/rattle-types             # Mac, Linux and Windows
```

Then, in your project:

```sh
rattle-types init       # writes rattle.types, a GitHub workflow, and lets git merge by function
rattle-types            # checks
rattle-types run -- make test     # checks, and only then builds or tests, in any language
```

## What you get

- **All or nothing.** A function with a rattle line is covered whole, and so is all it calls. Start with one function and go on from there.
- **A way out that everyone can see:** `rattle:trust REASON`.
- **A gentle start:** above a rattle line, `rattle:weak` turns code that the tool cannot read into a warning that says the function is not checked.
  What it can read is checked as ever. A fully covered function cannot call a weak one, and strict files do not allow it.
- **Strict files.** There every function needs a line, and nobody may call it with something unchecked.
- **Fast again and again.** Answers are kept by a fingerprint of the function. Only what changed is checked, also in GitHub Actions.
- **It works alone.** No account and no server. Nothing is sent.

## The full check, as we recommend it

Every answer above comes from a small prover of its own. With `--full`, [Rattle](https://github.com/punnerud/rattle-mpe)'s proof checker AnTT has to
accept each proof too.

| Where | Command | When |
|---|---|---|
| your machine | `rattle-types` | all the time: seconds |
| Mac with Apple silicon, or x86 Linux | `rattle-types --full` | to see the proofs accepted here |
| GitHub Actions on Linux | `full: true`, written by `rattle-types init` | a check on every pull request |

The first `--full` fetches AnTT (48 MB, pinned by its SHA-256) and its libraries. Both caches stay: an unchanged function is not checked again.

## Translate between languages

```
rattle-types translate shop.py --to go --out shop.go
```

The functions of a file are written in Python, JavaScript, TypeScript, Java, C or Go, from a file in one of them, or in SQL:
PostgreSQL, MySQL, MariaDB and SQLite. A list that SQL counts from 1 is counted from 0 where it arrives. Names and comments follow,
and so does the `rattle:` line. An `int` without bounds is the new language's `int`; a range that does not fit in it is refused. **Only what is safe to translate is written:**

- the function must be proved: no division by 0, no index outside a list, no number that leaves its range;
- how a quotient and a rest round is written out where the two languages differ (`-7 // 2` is -4 in Python, `-7 / 2` is -3 in Go);
- what is written is checked again as code of the new language, and is left out if it is not proved there too.

There is often more than one right way to write a function. The tool picks the cheapest of those it knows, as an optimizer does:
the proof is what must hold, and the cost is what is made small. By default that is fewest imports, then fewest functions, lines and
characters; `--cost lines,characters` changes what counts first. The shorter forms are `if`/`else` as one value and a loop over the
items instead of over their places. A form is used only if every function is still proved. Where a language has no `min` and `max`, they
are written in the line, not as one more function.

A function that cannot be translated is named, with its line and the reason, and the command ends with 1. Today that is whole numbers,
true and false, lists of numbers, `if`, loops and calls within one file. Text, records, objects, maps, errors that are thrown and lists
that grow are not translated, and neither is a class, a `package` or an `import`: the result is the functions, not the program.

[src/cli/tests_translate.py](src/cli/tests_translate.py) translates random functions, and translates them back, and compares the
answers with each language's own compiler.

## Records

Works in 21 languages: each has a `records` file in its `lang/<name>/examples/`. A parameter that holds several values is described field by field in the line, and each field read is a value of its own in the proof:

```
// rattle: (seat: {price: Money, count: 1 <= self <= 10}) -> int
```

A function may only read the fields. Setting one, setting the parameter anew or calling a method of it is refused, and a record is
handed on only to a checked function, where every field is shown to fit. A field is taken to be a plain value: if it is a property
that runs code, the line is a promise that nothing checks. Fields are whole numbers, true or false, or text. Dart needs parentheses
around a field in a division.

A name before a function, as in `Rules.fare(x)`, has to be where `fare` lies: its class, module, file or folder. An alias of
an import is not followed, and such a call is refused.

A method describes the fields of its object the same way, under `this` (`self` in Python, Rust and Swift; the receiver's name in
Go). It works in Python, Rust, Go, Swift, Java, TypeScript, JavaScript, C#, Kotlin, PHP and C++:

```
# rattle: (self: {seats: Seats}, total: Money) -> int
```

The method may only read them. It may not call code that is not checked, and in Java, C#, C++, Kotlin and Swift, where a field can be set
without naming its object, no other function of yours. Checked code may not yet call such a method.

## Errors that are caught

`try` and `catch` are read in Python, JavaScript, TypeScript, Java, C#, C++, PHP, Kotlin, Dart and Ruby:

```python
# rattle: (total: Money, seats: int) -> int
def each(total, seats):
    try:
        n = read_seats(seats)      # rattle:trust it reads a file, and may raise
        return total // n
    except ValueError:
        return 0
```

Nobody knows how far a `try` came when it was cut short, so a handler may not use what the `try` sets. A mistake that the check finds,
such as a division by zero, is still a mistake inside a `try`: test the number first. `finally`, `else`, filters and resources are refused.

## Neural networks

Neural networks are treated as one more "language", with environments as SQL has: **PyTorch** is the only one so far.
[More on its page](lang/neural/README.md).

```
rattle-types translate fare.py --to neural --out fare_net.py
```

A proved function is written as a PyTorch network of `Linear` and `ReLU` layers **that computes it exactly**. Nothing is trained: the
weights are worked out from the program. The written file has, for each network:

| | |
|---|---|
| `net_fare()` | the network |
| `prove(net, RANGES_fare, PROMISE_fare)` | does the answer stay within what the `rattle:` line promises, for every input? Shown from the weights, without running all inputs |
| `verify(net, fare, RANGES_fare)` | tries every input against the function itself, where there are few enough |
| `program(net)` | the network written back as Python, one function per neuron |

- **Kept**: with `cache=True` (or a folder), `prove()` answers at once for a network it has proved: its name is a fingerprint of the weights,
  ranges and promise. After more training it starts from the way the ranges were cut before and computes every bound anew. The folder
  is local and is believed; the shared cache server does not take networks.
- **Exact** within the ranges of the line, for whole numbers: `+`, `-`, `*` by a constant, comparisons, `min`, `max`, `abs`, `if`,
  loops of a known length, calls, and division by a constant. Two values multiplied with each other are refused.
- **After training** the construction guarantees nothing. `prove()` can still show the promise of the line, "proved", "wrong" with an
  input that breaks it, or "not proved". That is a bound on the answer, not that the answer is the right one.
- `program()` needs no ranges, but whole weights. A network with other weights has no exact program and is refused.
- Small programs and small networks: both the number of neurons and the work of `prove()` grow quickly.

## Many people or agents at once

Git merges lines. This merges functions, and then checks the result:

| Two branches | |
|---|---|
| change two functions, or add one each at the same place | goes through, also where git gives up |
| change the same function | stops |
| one narrows a type, the other calls the function with something that no longer fits | stops, and names the line |

```sh
rattle-types merge-check A B                          # would they collide?
rattle-types merge B                                  # merge, if they do not
rattle-types claim src/shop.py::each --as agent-1     # nobody else takes this function now
rattle-types claims                                   # who works on what, in all worktrees
```

On GitHub the workflow from `init` compares each pull request with the open ones before it. Those that overlap stop, the others go through.

The check reports; it does not by itself lock the merge button. To have GitHub refuse the merge, open **Settings → Branches**, add a
rule for your main branch, turn on **Require status checks to pass before merging** and pick `types`. GitHub offers this for public
repositories, and for private ones on a paid plan.

## Languages

The number is how much of the plan is done. 60% means: own types, division, lists, overflow, loops, calls, strict files, merges and the cache
work, and every example gives the same answers as the language's own compiler. What remains is text, decimals, records, maps, objects,
caught errors, functions as values, and a place in the language's own build.

SQL is PostgreSQL, [MySQL, MariaDB and SQLite](lang/sql/README.md#mysql-mariadb-and-sqlite).

<!-- languages: written by src/anyport/progress.py -->
1. [JavaScript](lang/javascript/README.md) 80%
2. [Python](lang/python/README.md) 90%
3. [Java](lang/java/README.md) 80%
4. [PHP](lang/php/README.md) 80%
5. [C#](lang/csharp/README.md) 80%
6. [TypeScript](lang/typescript/README.md) 80%
7. [C++](lang/cpp/README.md) 80%
8. [Ruby](lang/ruby/README.md) 75%
9. [C](lang/c/README.md) 70%
10. [Swift](lang/swift/README.md) 75%
11. [Go](lang/go/README.md) 80%
12. [R](lang/r/README.md) 65%
13. [Shell](lang/shell/README.md) 65%
14. [Kotlin](lang/kotlin/README.md) 80%
15. [Scala](lang/scala/README.md) 70%
16. [PowerShell](lang/powershell/README.md) 65%
17. [Dart](lang/dart/README.md) 75%
18. [Objective-C](lang/objc/README.md) 70%
19. [Rust](lang/rust/README.md) 75%
20. [SQL](lang/sql/README.md) 65%
21. [MATLAB](lang/matlab/README.md) 65%
22. [Perl](lang/perl/README.md) 65%
23. [Fortran](lang/fortran/README.md) 65%
24. [Object Pascal](lang/pascal/README.md) 70%
25. [Lua](lang/lua/README.md) 70%
26. [COBOL](lang/cobol/README.md) 60%
27. [Julia](lang/julia/README.md) 70%
28. [Zig](lang/zig/README.md) 70%
29. [Ada](lang/ada/README.md) 70%
30. [Neural networks](lang/neural/README.md) 42%
<!-- end -->

## More

| | |
|---|---|
| [`lang/`](lang/README.md) | one folder per language: examples, and what is particular to it |
| [`src/`](src/README.md) | the code, its tests, and what has been measured |

A line in full: `rattle: (total: int, xs: [Money], off: Percent?) -> Money`. `[ ]` is a list, `?` may be missing, `[Money; n]` has at least `n`
items. A cache that several machines share: `RATTLE_TYPES_CACHE_URL` (off until you set it).

## Licence

Apache-2.0, see [LICENSE](LICENSE).
