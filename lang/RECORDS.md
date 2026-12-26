# Records, methods and caught errors

## Records

Works in 21 languages: each has a `records` file in its `<name>/examples/`. A parameter that holds several values is described field by field in the line, and each field read is a value of its own in the proof:

```
// rattle: (seat: {price: Money, count: 1 <= self <= 10}) -> int
```

A function may only read the fields. Setting one, setting the parameter anew or calling a method of it is refused, and a record is
handed on only to a checked function, where every field is shown to fit. A field is taken to be a plain value: if it is a property
that runs code, the line is a promise that nothing checks. Fields are whole numbers, true or false, or text. Dart needs parentheses
around a field in a division.

A name before a function, as in `Rules.fare(x)`, has to be where `fare` lies: its class, module, file or folder. An alias of
an import is not followed, and such a call is refused.

A method describes the fields of its object the same way, under `this` (`self` in Python, Rust and Swift; the receiver's name in
Go). It works in Python, Rust, Go, Swift, Java, TypeScript, JavaScript, C#, Kotlin, PHP and C++:

```
# rattle: (self: {seats: Seats}, total: Money) -> int
```

The method may only read them. It may not call code that is not checked, and in Java, C#, C++, Kotlin and Swift, where a field can be set
without naming its object, no other function of yours. Checked code may not yet call such a method.

## Errors that are caught

`try` and `catch` are read in Python, JavaScript, TypeScript, Java, C#, C++, PHP, Kotlin, Dart and Ruby:

```python
# rattle: (total: Money, seats: int) -> int
def each(total, seats):
    try:
        n = read_seats(seats)      # rattle:trust it reads a file, and may raise
        return total // n
    except ValueError:
        return 0
```

Nobody knows how far a `try` came when it was cut short, so a handler may not use what the `try` sets. A mistake that the check finds,
such as a division by zero, is still a mistake inside a `try`: test the number first. `finally`, `else`, filters and resources are refused.
