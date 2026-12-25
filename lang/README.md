# Languages

One folder for each of the [25 languages](../README.md#languages): what is particular to it, and two example files. The examples are the same
in every language, so you can compare.

| | |
|---|---|
| [`rattle.types`](rattle.types) | the types that all the examples use |
| `*/examples/fares.*` | division, percent, hours of the day, calls |
| `*/examples/stock.*` | lists, loops, sums |

A line marked `want` is a mistake put there on purpose. The tests demand that each of them is found, and that nothing else is.

## What is taken for granted

- No list has more than 2^31 - 1 items.
- Code without a rattle line may call a function that has one with anything. That is a warning, and an error in a `strict` file.
- The parsers are [tree-sitter](https://tree-sitter.github.io)'s. Where a parser groups `a - b - c` in another way than the language does, the check goes by the language's own rules.
- Without `--antt` the answers come from rattle-types' own prover. With it, [AnTT](https://github.com/punnerud/rattle) has to accept every proof.

## A new language

One entry in [`src/anyport/profiles.py`](../src/anyport/profiles.py) says how it divides, counts, overflows and loops. `src/anyport/real.py` then runs its
examples with the language's own compiler, and the answers have to be the same.
