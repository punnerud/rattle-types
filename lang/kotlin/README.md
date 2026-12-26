# Kotlin

<!-- shared -->
## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No Kotlin tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

There are two ways, and they can stand in the same project.

**The comment that is the same in all languages** (`rattle-types`, see [the front page](../../README.md)):

```kotlin
// rattle: (total: Money, seats: Seats) -> int
fun each(total: Int, seats: Int): Int = total / seats
```

**The older way in Kotlin's own types** (`rtcheck`, one file built from `src/cli`). It reads more of the language, and is the rest of this page.
<!-- /shared -->

Write the condition above a value class with one integer:

```kotlin
//rattle:type self != 0
@JvmInline
value class NonZero(val v: Int)

fun share(total: Int, n: NonZero): Int = total / n.v   // cannot divide by zero
```

`NonZero(x)` is the only way to make one, and `rtcheck types` fails where `x` might not fit:

```
shop/a.kt:6:20: not shown to be a NonZero: NonZero needs self != 0. [...] Either it can happen, or the checker cannot see why not: test the value first, or say a wider range in the line
```

To Kotlin the line is a comment. The compiled program is the same, and nothing is added at run time. A `typealias` is not a type
of its own, so it cannot have a condition.

## Turn it on

The check is a command of its own, not a part of the Kotlin build. It needs Python 3.12 or later, a JDK 21 or later and the
Kotlin compiler 2.5 (`RTCHECK_KOTLIN_HOME`). If a tool is missing it says so and fails.

```sh
rtcheck types src/       # exit status 0: every value of every type is shown to meet its condition; 1: it is not
```

Give it **every** `.kt` file that has a type or uses one, in one command: names are looked up in the files that are given and
nowhere else, and a type whose file is left out is not checked. A Gradle task in front of the compiler (an example to adapt:
the command is tested, this task is not):

```kotlin
val rattleTypes = tasks.register<Exec>("rattleTypes") {
    commandLine("rtcheck", "types", "src")
}
tasks.named("compileKotlin") { dependsOn(rattleTypes) }
```

In CI it is the same command as a step of its own.

## What is guaranteed

**A function that has a Rattle type is covered as a whole, and so is everything it calls.** It "has" one if such a type is in
its signature or a value of one is used in it. So are getters, setters, first values of properties and `init` blocks. In all of
these:

- no index out of range, no division by zero, no `!!` on null, no negative array size, no `coerceIn` with its bounds in the
  wrong order;
- no `throw`, `require`, `check`, `error`, `TODO` or `assert` that can be reached;
- every call goes to a function of the given files, which is then covered too, or to one of a short list of the standard
  library that does not throw (`javaport/kmust.py`), which is trusted and not proved;
- code that the checker does not read is an error;
- a value of a Rattle type is not read before it has been set.

In **every** function, covered or not, a value of a Rattle type that is made must meet its condition. In code that the checker
does not read (a lambda, say) only a number that is written out can be checked, so anything else is refused there. `::NonZero`,
an import of a type under another name, a `typealias` of one, a second constructor, an `init` block in the type and `@JvmName`
on a function with such a type are refused.

A condition must hold for the function by itself: test a plain number first, or give the parameter a Rattle type.

## What is read, and what is not

The reader parses Kotlin but does not resolve types. It knows the type of an expression only from the declarations in the given
files and a list of the standard library, and reports what it cannot tell. It does not guess from names.

Read: `Int`, `Long`, `Short`, `Byte`, `Boolean`, `Char`; arrays, lists and strings (reading, and storing into arrays); `if`, `when`, `for`
over ranges, arrays and lists, `while`, `do`; null tests and `?.` and `?:`; functions, extensions, members of `final` classes,
objects and companions; plain and data classes; simple getters.

Not read, and therefore an error in a covered function: lambdas (so also `map`, `forEach`, `let`), local functions, `try`,
generic functions and classes, `open`, `abstract`, interface and `override` members, overloads and other names that can mean two
things, operators of your own, `vararg`, `suspend`, delegated and `lateinit` properties, destructuring, labels, floating point
arithmetic, adding to or removing from a collection, `==` or a string template on a class whose `equals` or `toString` could be
any code. A function without Rattle types may use all of them.

## Not covered

- Running out of memory or stack, loops without end, data races (a property that another thread changes between the test and
  the use), and whether the result is the one you meant.
- Values that come in from where nothing is checked: Java code, reflection, serialization and other deserialisers, unchecked
  casts in code without Rattle types. Read an `Int` there and convert it.
- Callers outside the given files: a library's public function that takes `NonZero` trusts whoever compiled against it.
- Files that are not given, `.kts` scripts (the build files too) and `.java` files.
- A list of your own that implements `List` or an array given to a covered function and changed by another thread. A list that
  a parameter declares as `List<Int>` is taken to behave as the standard ones do.
- Exceptions of the JVM itself that come from another compiled version of a library than the source that was read.

## The way out

```kotlin
//rattle:trust the column has CHECK (n <> 0)
fun fromRow(x: Int): NonZero = NonZero(x)
```

Nothing in this function is checked. The reason is required, the command lists them all, and `grep -rn rattle:trust` finds them.
`//rattle:safe` above a function asks for it to be covered although it has no Rattle type.

## Ready types

`num/Num.kt` is ordinary Kotlin with `NonZero`, `Positive`, `Natural`, `Percent`, `Port`, `Month`, `Hour`, `Minute` and
`Second`, and a function for each that tests a number from outside: `toNonZero(x)` is `null` if it does not fit. Copy the file
into your sources, so that the command sees it.

## Types of your own

The ready types use nothing that you cannot use yourself. A condition compares `self` with constants, joined by `&&`:

```kotlin
const val SEATS = 40

//rattle:type 1 <= self && self <= SEATS
@JvmInline
value class Seat(val v: Int)
```

It works on `Int`, `Long`, `Short` and `Byte`. A constant must be a `const val` of the same file. A condition that is not
understood is an error, and so is a `//rattle:` comment anywhere but directly above its declaration.

## How it is tested

`python3 -I src/cli/tests_kotlin_types.py`: every line marked `want` in `tests/holes` is reported and no other line is;
`tests/fine` passes; small programs with wrong comments fail; and 400 random functions are compiled with `kotlinc`, with types
that throw on a forbidden value, where no accepted function may throw in 6,000 calls (and most of the rejected ones do).

## Other checks

```sh
rtcheck check src/File.kt
```

reads one file alone and gives, for each index and division, a proof plan (or, with `--antt`, a proof that Rattle's proof checker
accepted), the reason why there is none, or the condition that callers must meet. Rattle types have no `merge-check` and no
check inside `kotlinc` yet; [Go](../go/README.md) has both.

The adapter is [`javaport/`](../../src/javaport/README.md): `kmodel.py` (the project), `kmust.py` (the reader of covered code) and
`cli/app/ktypes.py` (what is covered).
