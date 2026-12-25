# Languages

One folder for each language that rattle-types reads. Start in the folder of your language: it says what is checked, how to
turn it on, and what is not covered.

| Language | Ready types and types of your own | Stops the ordinary build | What is checked | `merge-check` |
|---|---|---|---|---|
| [Go](go/README.md) | **yes** | **yes, plain `go build`** | index, slice, division, shift, nil, `panic`, and everything a typed function calls | **yes** |
| [Python](python/README.md) | **yes** | in CI or a hook: `rtcheck types` | **everything a typed function does and calls**; elsewhere index, division, shift | yes, not yet for conditions |
| [Java](java/README.md) | **yes** | in CI or a build task: `rtcheck types` | **everything a typed method does and calls**; elsewhere index, division | no |
| [Kotlin](kotlin/README.md) | **yes** | in CI or a build task: `rtcheck types` | **everything a typed function does and calls**; elsewhere index, division | no |
| [C](c/README.md) | not yet | no | index, division, shift, overflow, null | no |
| [SQL](sql/README.md) | no | no | the rewrite rules of query plans, not the queries | no |
| Rust, C++, C# | no adapter yet | | | |

**The rule for every language, Go first:** a function that has a Rattle type is covered as a whole, and so is whatever it calls.
What cannot be covered is an error and never a silent gap; the only way past it is a comment with a reason that anyone can search for.
For code that talks to a database or a network there is a weaker promise, chosen by a visible `rattle:weak` on the function: what
cannot be followed there is a warning. Python has it today; Go, Java and Kotlin are next.

The twenty languages that we want to support are listed in the [main README](../README.md#the-twenty-languages-we-want).

A new language needs its own parser's syntax tree, an adapter to `shared/tree.py`, and tests against the real language.
The rule itself is `shared/cover.py`, and conditions are read by `shared/refine.py`: an
adapter only says what a function does and where values of such a type are made.
`goport/` and `cport/` are the newest examples, and DESIGN.md 14 has the whole path to Rattle's MIR.
