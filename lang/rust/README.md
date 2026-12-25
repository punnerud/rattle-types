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

## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No Rust tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.rs`](examples/fares.rs), [`stock.rs`](examples/stock.rs). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In Rust

- Overflow is a problem, as it stops a debug build.
- The borrow checker stays Rust's own; this adds what a number may be. `a.rem_euclid(b)`, `%`, `/`, `xs.len() as i64` and `xs[i as usize]` are read.
- For whole crates there is [Rattle](https://github.com/punnerud/rattle), a Rust with proofs.
