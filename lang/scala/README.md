# Scala

Say in a comment above a function what its numbers may be:

```scala
// rattle: (total: Money, seats: Seats) -> int
def each(total: Int, seats: Int): Int = total / seats
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`Fares.scala`](examples/Fares.scala), [`Stock.scala`](examples/Stock.scala). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Scala

- `int` has 32 bits and goes round when it is full. The check follows it round, so a value that may go round does not meet a type by luck.
- `xs(i)` is read as an item where `xs` is a list in the rattle line.
- The last expression is the result, `for (x <- xs)` and `0 until n` are read. Scala's own `match` is not read yet.
