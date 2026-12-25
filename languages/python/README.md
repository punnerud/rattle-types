# Python

```sh
rtcheck check pkg/                    # each function alone
rtcheck check pkg/ --project          # with the project around it: annotations, calls and what callers must give
rtcheck merge-check main one-branch other-branch
```

Every division, item access and shift gets an answer: a proof plan (or, with `--antt`, a proof that Rattle's proof checker
accepted), the reason why there is none, or the condition that callers must meet. Nothing is imported or run.

**Types.** With `--project` your ordinary annotations are read. Python does not enforce them, so a result that rests on one says so
(`declared`). There are no Rattle types with conditions for Python yet, and a function is not covered as a whole as in
[Go](../go/README.md).

**Not covered:** exceptions other than those of `//`, `%`, `/`, indexing and shifts; anything that depends on code that the
adapter does not know, which is reported as a guess and never as a proof.

The adapter is `pyport/`, and [cli/README.md](../../cli/README.md) has every command.
