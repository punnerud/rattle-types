# Objective-C

Say in a comment above a function what its numbers may be:

```objectivec
// rattle: (total: Money, seats: Seats) -> int
int each(int total, int seats) {
  return total / seats;
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.m`](examples/fares.m), [`stock.m`](examples/stock.m). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Objective-C

- The C part of the language is read; messages in `[ ]` are not yet, except in functions marked `rattle:trust`.
- A pointer has no length, so the line says it: `xs: [Money; n]` means that `xs` has at least `n` items.
- `.m` is MATLAB's ending too. A file with `#import`, `@interface` or `//` counts as Objective-C.
