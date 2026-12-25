# Rust

Say in a comment above a function what its numbers may be:

```rust
// rattle: (total: Money, seats: Seats) -> int
pub fn each(total: i64, seats: i64) -> i64 {
    total / seats
}
```

`Seats` is `1 <= self <= 500`, from the file [`rattle.types`](../rattle.types) that all languages share. So this never divides by zero, and
neither does anything it calls. A caller that may give `0` is told so before the program runs.

```sh
rattle-types            # checks everything below this folder
```

Examples, each with mistakes put there on purpose (`want`): [`fares.rs`](examples/fares.rs), [`stock.rs`](examples/stock.rs). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Rust

- Overflow is a problem, as it stops a debug build.
- The borrow checker stays Rust's own; this adds what a number may be. `a.rem_euclid(b)`, `%`, `/`, `xs.len() as i64` and `xs[i as usize]` are read.
- For whole crates there is [Rattle](https://github.com/punnerud/rattle), a Rust with proofs.
