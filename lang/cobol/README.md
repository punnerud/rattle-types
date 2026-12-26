# COBOL

Say in a comment above a function what its numbers may be:

```cobol
      * rattle: (total: Money, seats: Seats) -> int
       IDENTIFICATION DIVISION.
       PROGRAM-ID. EACH.
       DATA DIVISION.
       LINKAGE SECTION.
       01 TOTAL PIC S9(9) COMP-5.
       01 SEATS PIC S9(9) COMP-5.
       01 PART PIC S9(9) COMP-5.
       PROCEDURE DIVISION USING TOTAL SEATS PART.
           DIVIDE TOTAL BY SEATS GIVING PART.
           GOBACK.
       END PROGRAM EACH.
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

No COBOL tools are needed for the check. In GitHub Actions: `uses: punnerud/rattle-types@main` with `full: true`.

Examples, each with mistakes put there on purpose (`want`): [`fares.cbl`](examples/fares.cbl), [`stock.cbl`](examples/stock.cbl). How to install, and what a rattle
line can say: [the front page](../../README.md).

## In COBOL

- Fixed format. A program is a function: the last name in `PROCEDURE DIVISION USING` is the result, and the rattle line names the others. `START-AT` is `start_at` there.
- A result has to fit in its `PICTURE`. COBOL drops the first digits, or the sign, without a word.
- `CALL` hands over an address. An argument with another `PICTURE` than the called program has is a problem, and so is a change of an argument.
- `VALUE` does not count as setting an item, because `WORKING-STORAGE` keeps what the last call left there.
- `/` keeps its decimals until the result is stored, so it is read last in a `COMPUTE`, in `DIVIDE`, and in `FUNCTION INTEGER` or `INTEGER-PART`.
- Read: `COMPUTE`, `MOVE`, `ADD`, `SUBTRACT`, `MULTIPLY`, `DIVIDE`, `IF`, `PERFORM UNTIL` and `VARYING`, `CALL`, and tables with `OCCURS`. The name of a paragraph may stand there, but nothing can `PERFORM` it. `EVALUATE` is read with `WHEN`, `THRU` and `OTHER`. Not yet: files, `COPY`, decimals and text.
- `rattle-types translate PAYROLL.cbl --to python` writes a proved program as a function; the last name in `USING` becomes its result.
