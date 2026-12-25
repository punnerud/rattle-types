# Swift

Say in a comment above a function what its numbers may be:

```swift
// rattle: (total: Money, seats: Seats) -> int
func perSeat(_ total: Int, _ seats: Int) -> Int {
    total / seats
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.swift`](examples/fares.swift), [`stock.swift`](examples/stock.swift). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Swift

- `int` has 64 bits. A result that may not fit is a problem: Swift would stop the program.
- `/` and `%` cut towards 0.
- `guard`, `for x in xs`, `0..<n` and `if let` free code with whole numbers are read.
