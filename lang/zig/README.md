# Zig

Say in a comment above a function what its numbers may be:

```zig
// rattle: (total: Money, seats: Seats) -> int
pub fn each(total: i64, seats: i64) i64 {
    return @divTrunc(total, seats);
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.zig`](examples/fares.zig), [`stock.zig`](examples/stock.zig). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Zig

- Overflow is a problem: it stops a safe build, and is undefined in a fast one.
- `@divTrunc`, `@divFloor`, `@rem`, `@mod`, `@min` and `@max` are read. A conversion is written `@as(usize, @intCast(i))`, and has to fit.
- `while (...) : (i += 1)`, `for (xs) |x|` and `for (0..n) |i|` are read. Errors, optionals and `defer` are not yet.
