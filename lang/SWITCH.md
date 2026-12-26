# switch, match, when, case

A branch that is chosen by a value is read in every language here that has it, but the shell and R. The checker sees a chain of ifs, so what a
branch knows of the value counts in it:

```c
// rattle: (kind: int, seats: 1 <= self <= 500) -> 0 <= self <= 1000
int price(int kind, int seats) {
    switch (kind) {
        case 1:
        case 2: return 1000 / seats;
        case 0: return 0;
        default: return 1000 / kind * 0;     // kind is not 0 here
    }
}
```

- **What a branch may name:** numbers, texts, true and false, several of them, and a range where the language has one (`2..=3`, `in 2..3`, `2 THRU 3`).
  Go, Kotlin, Ruby and COBOL may leave the value out and put a test in each branch.
- **Refused, and said with its line:** a branch that runs on into the next one, a `break` in the middle of a branch, a branch that takes the
  value under a new name, a test on a branch (`case 1 if ...`), named constants, and a value with a call in it. Put that in a variable first.
- **No branch for the rest:** where the language then stops with an error (Scala, and a `match` or `switch` that gives a value), it has to be shown that it cannot happen.
- **The shell:** its `case` compares texts, and 01 is not 1 there. Use `if` and `-eq`.
