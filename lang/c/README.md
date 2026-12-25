# C

Say in a comment above a function what its numbers may be:

```c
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

Examples, each with mistakes put there on purpose (`want`): [`fares.c`](examples/fares.c), [`stock.c`](examples/stock.c). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In C

- Overflow of a signed number is undefined behaviour, so it is a problem. An unsigned one goes round.
- A pointer has no length, so the line says it: `xs: [Money; n]` means that `xs` has at least `n` items.
- The older adapter in [`src/cport/`](../../src/cport/README.md) reads structs and pointers as well, without rattle lines.
