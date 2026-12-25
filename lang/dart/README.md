# Dart

Say in a comment above a function what its numbers may be:

```dart
// rattle: (total: Money, seats: Seats) -> int
int each(int total, int seats) {
  return total ~/ seats;
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.dart`](examples/fares.dart), [`stock.dart`](examples/stock.dart). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Dart

- `int` has 64 bits and goes round when it is full. The check follows it round, so a value that may go round does not meet a type by luck. On the web Dart's numbers are JavaScript's, and that is not checked.
- `~/` cuts towards 0, and `%` is never negative.
- `xs[i]`, `xs.length`, `xs.add(x)` and both kinds of `for` are read.
