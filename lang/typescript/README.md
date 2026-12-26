# TypeScript

Say in a comment above a function what its numbers may be:

```typescript
// rattle: (total: Money, seats: Seats) -> int
export function each(total: number, seats: number): number {
  return Math.trunc(total / seats);
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No TypeScript tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.ts`](examples/fares.ts), [`stock.ts`](examples/stock.ts). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In TypeScript

- Read: `if`, `while`, `for (;;)`, `for (const x of xs)`, `Math.min`, `max`, `abs`, `floor`, `trunc`, and `ceil` of a division by a number. Not read: `for ... in` (its keys are texts), `forEach`, `map`, `filter` and other callbacks: write the loop.
- Numbers are exact up to 2^53. A result that may be larger is a problem, because the language would round it without a word.
- `/` gives a decimal number, so a whole number is asked for: `Math.floor(a / b)` or `Math.trunc(a / b)`.
- This stands beside `tsc`, which checks that a value is a `number`. This checks which numbers it can be.
