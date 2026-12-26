# Python

<!-- shared -->
## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No Python tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

There are two ways, and they can stand in the same project.

**The comment that is the same in all languages** (`rattle-types`, see [the front page](../../README.md)):

```python
# rattle: (total: Money, seats: Seats) -> int
def each(total, seats):
    return total // seats
```

**The older way in Python's own types** (`rtcheck`, one file built from `src/cli`). It reads more of the language, and is the rest of this page.
<!-- /shared -->

Write the condition where Python has a place for it, in `Annotated`:

```python
from typing import Annotated

NonZero = Annotated[int, "self != 0"]

def share(total: int, n: NonZero) -> int:
    return total // n          # cannot divide by zero
```

`rtcheck types src/` then fails where a value might break it, in any function of the files:

```
shop/a.py:12:23: not shown to be a NonZero: NonZero needs self != 0. It is one only if x != 0. Either it can happen, or the checker cannot see why not: test the value first, or say a wider range in the line
```

To Python, mypy and Pyright `NonZero` is `int`. Nothing is imported or run, and nothing changes at run time.

**This is an addition to mypy or Pyright and does not replace them.** They check that a value is an `int`; this checks what the
number may be, and that a function cannot raise. It takes plain annotations as true, so run both.

## Turn it on

Needs Python 3.12 or later for the tool.

```sh
rtcheck types src/             # exit status 1 if anything is wrong: for CI, or before a commit
```

Python has no build that could stop, so the check is only as good as the place where you run it. Give it all files that call typed
functions: a caller that it does not see is not checked. `--antt PATH --rattle DIR` has Rattle's proof checker judge every proof;
without it the answers are those of rattle-types' own prover.

## What is guaranteed

**A function that has a Rattle type is covered as a whole, and so is everything it calls.** It "has" one if such a type is in its
signature or is named in its body. In it, and in whatever it calls, no exception can be raised: no index out of range, no missing
key, no division by zero, no `None` where a number is needed, no name that is not set yet, no `raise` or failing `assert` that can
be reached. What the checker does not read is an error, and so is a call to anything that is not covered.

In **every** function of the files, a value that is given to a parameter with a condition must be shown to meet it. A typed function
that is passed on as a value (`map(share, xs)`, `f = share`, a decorator) is an error, since its calls cannot be followed.

A value of any other type (a class, a library's type, `Any`) may be kept, put in a list, returned, given on and compared with
`is`, which cannot raise. An attribute, a call, `==`, `if x:` or a text of it can, and is an error. Test it first
(`isinstance(x, int)`, also with `float`, `str`, `bytes` and `bool`), or read what you need in a function with `# rattle:trust`.

A covered function needs annotations on its parameters and its result. It may use `int`, `bool`, `float`, `str`, `bytes`, `None`,
`Optional`, `list`, `dict`, `set` and `tuple`; `if`, `while`, `for`, `assert`, comprehensions, f-strings without a format; and
those built-in functions and methods that cannot raise.

**Where it fits:** functions that compute. Code that is mostly database calls, requests and attributes of framework objects can
raise at every line. Put the computing in functions of its own and type those, and mark the rest `# rattle:weak` (below).

**Not covered:** running out of memory or stack; loops without end; numbers too large for Python to turn into a `float` or a text;
whether the result is the one you meant; plain types that are wrong (mypy's work); a subclass of `int` with rules of its own;
`getattr`, `globals()`, `exec`, and code outside the files that changes a module. A type from an installed package is not seen:
copy it into your project.

## Weak cover, for code that talks to the world

```python
# rattle:weak
def view(request, db, n: int):
    row = db.get(request.user.id)     # warning: not followed: db.get(), request.user.id
    if n == 0:
        return None
    return price(100 // n, row.rate)  # the division is shown; row.rate is not shown to be a Rate: an error
```

A database call can always fail, so such a function can never be covered in full. `# rattle:weak` above it, or above a method, asks
for less and says so: a division, an item or a shift that the checker understands and cannot show, and every value given to a type
with a condition, is still an **error**. What it cannot follow is a **warning** with its line: calls, attributes, items, loops over
unknown values, `raise`, names that may not be set. Warnings do not change the exit status. No annotations are needed. Operators and
texts of values of the wrong type get no warning (mypy's work). A fully covered function may not call a weak one, and a weak one
cannot promise a Rattle type as its result unless all of it is read. Full cover stays the default for every function with a Rattle type.

Two made-up applications with mistakes put in on purpose show both levels: [examples/](examples/README.md).

## The way out

```python
# rattle:trust printing does not raise here
def show(n: NonZero) -> None:
    print(n)
```

Nothing in this function is checked. The reason is required, every run lists the trusted functions, and `grep -rn rattle:trust`
finds them. **Not read yet** in a covered function: classes and methods, `try`, `with`, lambdas and nested functions, generators,
decorators, `match`, library calls, `pop`, and a condition inside `list[...]`. A function without Rattle types may use all of them.

## Ready types

[`rattle_num.py`](rattle_num.py) has `NonZero`, `Positive`, `Natural`, `Percent`, `Port`, `Month`, `Hour`, `Minute` and `Second`, and
a function for each that tests a number from outside: `to_non_zero(x)` gives `None` if it does not fit.

## Types of your own

The ready types use nothing that you cannot use yourself. A condition compares `self` with whole numbers or with names that the
module sets once, joined by `and`:

```python
SEATS = 40
Seat = Annotated[int, "1 <= self <= SEATS"]
```

A condition that is not understood is an error. Mark a function that has no such type and is to be covered anyway with
`# rattle:safe` on the line above it.

## The other commands

`rtcheck check pkg/` lists every division, item access and shift in ordinary code, with a proof plan, the reason why there is none,
or the condition that callers must meet; `--project` adds annotations and calls. `rtcheck merge-check` says whether two branches
collide, but does not look at conditions in `Annotated` yet: run `rtcheck types` on the merged code.

## How it is tested

`python3 -I src/cli/tests_python_types.py`: 102 ways to break the promise, each of which must be an error, and no other line; ordinary
code that must pass; and random functions that Python then runs on many arguments, where no accepted one may raise or give a
forbidden value. Random weak functions are run too: every line that raises (other than by a wrong type) must have had an error or a warning.
