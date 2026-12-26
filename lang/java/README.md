# Java

<!-- shared -->
## Install and run

```sh
brew install punnerud/rattle-types/rattle-types             # macOS and Linux
pipx install git+https://github.com/punnerud/rattle-types   # or this: Linux, macOS, Windows

rattle-types                  # check everything below this folder
rattle-types init             # set up this repository: rattle.types, merge check, GitHub workflow
rattle-types --full           # Rattle's proof checker judges too (Apple silicon and x86 Linux)
```

No Java tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

There are two ways, and they can stand in the same project.

**The comment that is the same in all languages** (`rattle-types`, see [the front page](../../README.md)):

```java
// rattle: (total: Money, seats: Seats) -> int
static int each(int total, int seats) {
  return total / seats;
}
```

**The older way in Java's own types** (`rtcheck`, one file built from `src/cli`). It reads more of the language, and is the rest of this page.
<!-- /shared -->

Write the condition above a record that holds one integer:

```java
//rattle:type self != 0
record NonZero(int v) {}

static int share(int total, NonZero n) {
    return total / n.v();           // cannot divide by zero
}
```

`rtcheck types` then fails where a value might break it:

```
src/main/java/App.java:3:32: not shown to be a NonZero: NonZero needs self != 0. It is one only if people != 0. Either it can happen, or the checker cannot see why not: test the value first, or say a wider range in the line
```

To Java the line is a comment and `NonZero` a record. The compiled program is the same, and nothing is added at run time.

## Turn it on

javac has no place for the check, so it is a command of its own, beside the build:

```sh
rtcheck types src/              # exit status 0: all is shown; 1: it is not
```

It needs a JDK 21 or later (`RTCHECK_JAVA_HOME`, or the system's) and Python 3.12 or later. It reads every `.java` file
below the paths that you give, and they must compile together: one error of javac and nothing is checked, which is a failure.
Libraries that they need go in `RTCHECK_CLASSPATH`. **Give it all your sources.** What it says rests on seeing every caller.

With Gradle (copy `rtcheck.pyz` beside `build.gradle`), so that `gradle check` runs it:

```groovy
tasks.register('rattle', Exec) {
    commandLine 'python3', 'rtcheck.pyz', 'types', 'src/main/java'
    doFirst { environment 'RTCHECK_CLASSPATH', sourceSets.main.compileClasspath.asPath }
}
tasks.named('check') { dependsOn 'rattle' }
```

With Maven (**this one has not been run**: the plugin's own libraries were not at hand):

```xml
<plugin>
  <groupId>org.apache.maven.plugins</groupId>
  <artifactId>maven-antrun-plugin</artifactId>
  <version>3.1.0</version>
  <executions><execution>
    <phase>process-classes</phase>
    <goals><goal>run</goal></goals>
    <configuration><target>
      <exec executable="python3" dir="${project.basedir}" failonerror="true">
        <arg value="rtcheck.pyz"/> <arg value="types"/> <arg value="src/main/java"/>
      </exec>
    </target></configuration>
  </execution></executions>
</plugin>
```

With dependencies, Maven has to hand their paths on in `RTCHECK_CLASSPATH` too.

In CI it is one step, after a JDK and Python are set up (also not run here):

```yaml
- uses: actions/setup-java@v4
  with: {distribution: temurin, java-version: 21}
- run: python3 rtcheck.pyz types src/main/java
```

## What is guaranteed

**A method that has a Rattle type is covered as a whole, and so is everything it calls.** It "has" one if such a type is in
its signature or anywhere in its body. In it, and in whatever it calls, also the static initialization that it sets off:

- no index out of range, no division by zero, no null followed or unboxed, no `switch` or `synchronized` on null, no negative
  array size;
- no `throw` or `assert` that can be reached, no cast that may fail, no store that may throw `ArrayStoreException`;
- every call goes to a method that is covered too. Methods of your own files follow by themselves. Of the JDK there is a short
  list of methods on numbers that never throw (`PRIMITIVE_STATICS` in `javaport/jcover.py`), which is trusted and not proved,
  besides `Math.abs`, `min`, `max`, `floorDiv`, `floorMod`, a few methods of `String`, and `ordinal`, `name` and `values` of enums;
- code that the checker does not read is an error.

In **every** file that is given, covered or not, each `new` of a type with a condition must be shown to meet it.

### null

A record is a reference, so a `NonZero` can be null. This is how that is settled:

- A **parameter** of such a type is not null in constructors, `static` and `private` methods, and methods of records and
  classes that neither `extends` nor `implements` anything and have no subclass among the files. Every call in the files is
  shown to pass no null.
- A **result** of such a type is not null, unless the method writes `return null` (also as an arm of `?:` or `switch`). Then the
  caller has to test it, as with `of` of the ready types.
- **Everything else may be null**: a field, also a `static final` one, an array item, a record's component, a parameter of a
  method that can be overridden or that implements an interface. Put it in a local variable and test it.

### What a condition must hold for

A condition must be shown by the method itself: test a plain parameter first, or give it a Rattle type. Fields and array items
are read anew every time, since something else may write them: `if (items != null) return items[0];` is reported when `items` is
a field. Copy it to a local variable.

## What is not guaranteed

- Running out of memory or stack, loops without end, deadlocks, data races, and whether the result is the one you meant.
  Arithmetic wraps around as Java's does: that is no error, though a wrapped number still has to meet a condition.
- **Code that the check does not see** can pass null to a covered method or make any value with `new`: files that you did not
  give, Kotlin and other JVM languages, generated classes, subclasses elsewhere. The record tests nothing at run time.
- **Reflection and deserialization** (also the JSON libraries) call the constructor with any number. Decode into an `int` and
  call `of`.
- A class path at run time that is not the one that was compiled.

## The way out

```java
//rattle:trust the column has CHECK (n <> 0)
static NonZero fromRow(int x) {
    return new NonZero(x);
}
```

Nothing in this method is checked, and what it returns is believed, also that it is not null. The reason is required, and
`grep -rn rattle:trust` finds them all. `//rattle:safe` above a method asks for cover without a type. Both stand on a line of
their own, directly above the method; a `//rattle:` comment that is not understood is an error.

## What is refused in covered code

Lambdas and method references, anonymous and local classes, generic methods and classes, calls of methods that can be
overridden or of an interface, calls into libraries beside the list above, `for` over anything but an array, patterns
(`instanceof String s`, patterns in `switch`), a `switch` that falls through, labels, `yield` in a block, try with resources,
`toString()` of an object in string concatenation, and native methods. A method that has no Rattle type and is not called from
one may use all of them.

## What the checker cannot see

It refuses some code that is right. A number that went through `float` or `double` is unknown to it. A loop's facts are not
always found: a binary search needs `if (m < 0 || m >= a.length) break;` before `a[m]`, and `(lo + hi) >>> 1` is not
followed, so write `lo + (hi - lo) / 2`. Sums of two large numbers may wrap, and it says so.

## Ready types

`num/` holds `NonZero`, `Positive`, `Natural`, `Percent`, `Port`, `Month`, `Hour`, `Minute` and `Second` as ordinary Java:
copy it into your sources. Each has `of`, which tests a number from outside and gives null if it is not one:

```java
NonZero n = NonZero.of(people);
return n == null ? 0 : total / n.v();
```

## Types of your own

The ready types use nothing that you cannot use yourself:

```java
static final int SEATS = 40;

//rattle:type 1 <= self && self <= SEATS
record Seat(int v) {}
```

The record has exactly one component, a `byte`, `short`, `char`, `int` or `long`, is not generic, and writes neither a
constructor nor that component's accessor. A condition compares `self` with constants, joined by `&&`. A constant is a
`static final` integer that is set to a number: of the same file, or written `Class.NAME`.

## How it is tested

`python3 -I src/cli/tests_java_types.py`, run on macOS with JDK 21 and Python 3.15: every line marked `want` in `tests/holes`
must be an error and no other line may be; `tests/fine` must pass; and 420 random methods, where no accepted one may throw or
make a forbidden value in 4,000 calls. The adapter is `javaport/jcover.py` and `cli/app/jtypes.py`.

## Without types

`rtcheck check src/File.java` looks for index and division faults in one file that nobody has marked. It gives each place a
proof plan (or, with `--antt`, a proof that Rattle's proof checker accepted), the reason why there is none, or the condition
that callers must meet. **Not there yet for Java:** a check inside the ordinary build, and `merge-check`.
