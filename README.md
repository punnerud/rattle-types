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

## Languages

The number is how much of the plan is done; each page says what is read and what is not. SQL is PostgreSQL, PL/pgSQL,
[MySQL, MariaDB and SQLite](lang/sql/README.md#mysql-mariadb-and-sqlite).

<!-- languages: written by src/anyport/progress.py -->
1. [JavaScript](lang/javascript/README.md) 85%
2. [Python](lang/python/README.md) 90%
3. [Java](lang/java/README.md) 85%
4. [PHP](lang/php/README.md) 85%
5. [C#](lang/csharp/README.md) 85%
6. [TypeScript](lang/typescript/README.md) 85%
7. [C++](lang/cpp/README.md) 85%
8. [Ruby](lang/ruby/README.md) 80%
9. [C](lang/c/README.md) 70%
10. [Swift](lang/swift/README.md) 80%
11. [Go](lang/go/README.md) 85%
12. [R](lang/r/README.md) 65%
13. [Shell](lang/shell/README.md) 65%
14. [Kotlin](lang/kotlin/README.md) 85%
15. [Scala](lang/scala/README.md) 75%
16. [PowerShell](lang/powershell/README.md) 70%
17. [Dart](lang/dart/README.md) 80%
18. [Objective-C](lang/objc/README.md) 70%
19. [Rust](lang/rust/README.md) 80%
20. [SQL](lang/sql/README.md) 65%
21. [MATLAB](lang/matlab/README.md) 65%
22. [Perl](lang/perl/README.md) 65%
23. [Fortran](lang/fortran/README.md) 65%
24. [Object Pascal](lang/pascal/README.md) 70%
25. [Lua](lang/lua/README.md) 70%
26. [COBOL](lang/cobol/README.md) 60%
27. [Julia](lang/julia/README.md) 75%
28. [Zig](lang/zig/README.md) 70%
29. [Ada](lang/ada/README.md) 70%
30. [Neural networks](lang/neural/README.md) 42%
<!-- end -->

At 60% own types, division, lists, overflow, loops, calls, strict files, merges and the cache work, and every example gives the same answers
as the language's own compiler. What remains is text, decimals, maps, objects, functions as values, and a place in the language's own build.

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

## For a coding agent

Put this in `AGENTS.md` or `CLAUDE.md`:

```
Run `rattle-types` after each change; 0 means proved, 1 means problems, 2 means it could not be answered.
- Above a function: `rattle: (name: RANGE, flag: bool, xs: [RANGE]) -> RANGE`, where RANGE is `0 <= self <= 100` or a type in rattle.types.
- The names are those of the parameters. `[RANGE; 1]` is a list with at least one item. A line cannot relate two parameters.
- "not shown: self <= 100. The checker can show 0 <= self <= 109" means that 109 can happen, or that the checker cannot see why not. If the number is wrong for the domain, correct the
  code. If not, narrow a parameter, widen the result, or test the value before it is used. Do not add a test that hides a real mistake.
- A sum over a list has no upper end that is known: give the result as `int`, or cap the sum inside the loop.
- "does not read" names the line. Write it with plain `if`, `switch`, loops and variables: no callbacks, no `map` or `filter`.
- Before you start on a function: `rattle-types claim FILE::FUNCTION --as NAME`. Before a merge: `rattle-types merge-check A B`.
```

`switch`, `match` and `when` are read in 23 languages, and `CASE` in SQL: [what a branch may say](lang/SWITCH.md). Maps are read in 16, written `[text: Money]`: [how](lang/MAPS.md).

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

`merge-check` also stops if one of the two is broken by itself, and says so. A claim is for a whole function or file, not for lines in it.
`init` tells git to use `rattle-types` in this clone; where the command is not found, git merges lines as before.

On GitHub the workflow from `init` compares each pull request with the open ones before it. Those that overlap stop, the others go through.

The check reports; it does not by itself lock the merge button. To have GitHub refuse the merge, open **Settings → Branches**, add a
rule for your main branch, turn on **Require status checks to pass before merging** and pick `types`. GitHub offers this for public
repositories, and for private ones on a paid plan.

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

From any language in the list to Python, JavaScript, TypeScript, Java, C or Go. Names, comments and the `rattle:` line follow. Only a proved
function is written, and it is proved again as code of the new language. What cannot be translated safely is named, with the reason.
[What is translated, and how](lang/TRANSLATE.md).

## Records, methods, caught errors and neural networks

- [Records and methods](lang/RECORDS.md): `(seat: {price: Money, count: 1 <= self <= 10}) -> int` says it field by field.
- [`try` and `catch`](lang/RECORDS.md#errors-that-are-caught) are read in ten languages.
- [Neural networks](lang/neural/README.md): a proved function written as an exact PyTorch network, and networks proved within a range.

## More

| | |
|---|---|
| [`lang/`](lang/README.md) | one folder per language: examples, and what is particular to it |
| [`src/`](src/README.md) | the code, its tests, and what has been measured |

A line in full: `rattle: (total: int, xs: [Money], off: Percent?) -> Money`. `[ ]` is a list, `?` may be missing, `[Money; n]` has at least `n`
items. A cache that several machines share: `RATTLE_TYPES_CACHE_URL` (off until you set it).

## Licence

Apache-2.0, see [LICENSE](LICENSE).
