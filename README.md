# rattle-types

**One type system for many languages.** Write down what a number may be, and the tool shows that a function never divides by zero or
reads outside a list. A proof checker ([AnTT](https://github.com/punnerud/rattle)) can stand behind the answer. Use the ready types or
make your own.

- **All or nothing.** A function with a Rattle type is covered whole, and so is all it calls. The way out is visible: `rattle:trust REASON`.
- **Safer merges.** `merge-check` says whether two branches collide, function by function.
- **Works alone.** No account and no server; nothing is sent. Looking a function up in an index of checked code is optional and off.

## Start

Python 3.12 or later. In [Go](lang/go/README.md) an ordinary `go build` checks the types; in Python, Java and Kotlin one command does:

```sh
python3 src/cli/build.py                          # makes src/scratch/cli/dist/rtcheck.pyz, one file with everything in it
python3 src/scratch/cli/dist/rtcheck.pyz types .  # checks the types below this folder
```

## Languages

The goal is the twenty most used languages. The order is [RedMonk's ranking of January 2026](https://redmonk.com/sogrady/2026/04/14/language-rankings-1-26/),
which counts code on GitHub and questions on Stack Overflow. CSS is on it too (shared 7th place) and stands below the table; SQL has its place here.
"Wanted" means that nothing is built, and no date is promised.

| | Language | Today |
|---|---|---|
| 1 | JavaScript | wanted, together with TypeScript; types would stand in JSDoc comments |
| 2 | [Python](lang/python/README.md) | **types**, full and weak cover |
| 3 | [Java](lang/java/README.md) | **types** |
| 4 | PHP | wanted |
| 4 | C# | wanted, among the next |
| 6 | TypeScript | wanted |
| 7 | C++ | wanted, among the next |
| 9 | Ruby | wanted |
| 10 | [C](lang/c/README.md) | checked, no types yet; among the next |
| 11 | Swift | wanted |
| 12 | [Go](lang/go/README.md) | **types**, in plain `go build` |
| 13 | R | wanted |
| 14 | Shell | wanted |
| 14 | [Kotlin](lang/kotlin/README.md) | **types** |
| 14 | Scala | wanted |
| 17 | PowerShell | wanted |
| 18 | Dart | wanted |
| 18 | Objective-C | wanted |
| 20 | Rust | wanted, among the next: Rattle's own home |
| – | [SQL](lang/sql/README.md) | the rules of query plans; types for queries wanted (a column that may be NULL, a divisor that may be 0) |

**HTML and CSS** are wanted as well, as another kind of check. Nothing in them runs and fails, so there is no division or index to
prove. What can be checked is that names meet: an `id`, a class or a link that a page, a style sheet or a script uses exists where it points.

## Where things are

| | |
|---|---|
| [`lang/`](lang/README.md) | one folder per language: how to use it, ready types, examples |
| [`src/`](src/README.md) | the code, its tests, and what has been measured |

## Licence

Apache-2.0, see [LICENSE](LICENSE).
