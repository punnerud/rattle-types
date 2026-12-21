# Lines for an agent's instructions

Paste into the instructions of an agent that reviews Python changes. `rtcheck.pyz` is the one file that
`cli/build.py` writes; set `RTCHECK_INDEX` to the index's folder or URL, or leave it unset.

```
## Checking divisions, item accesses and shifts with rtcheck

Before you approve a change to Python code, run:

    python3 -I rtcheck.pyz check --diff <base-rev> --json --brief

It lists every function whose checking tree changed (also one whose own text did not change but a module
constant it uses did), and for each division, `a[i]` and shift a `status`:

- `validated`: an index holds a checker's result for exactly this code. Read `grade`.
- `planned`: a proof plan exists that NO checker has judged. Do not call it proved.
- `unknown`, `not tried`: nothing shows that the site is safe. Read the code at `line` yourself; `local.reason`
  says what is missing. This is where a ZeroDivisionError or IndexError can hide.
- `no obligation`: nothing to show.

Rules:
1. Never write "proved" or "verified" unless the status is `validated` or `proved (local)`, and then repeat the
   grade. If `guessed` is true, say "under guessed assumptions": the result is conditional.
2. If `moved_to_caller` is true, the site is safe only if every caller meets `local.preconditions`; check the
   callers in the diff.
3. `similar, not validated` entries are places to look, never evidence about this code.
4. `index unreachable`, `index error` and `no index configured` mean no answer from the index, not "not found".
5. The tool reads each function alone in its file and never runs code. It does not replace tests.
6. Exit status 0 means it ran; 2 is a usage error; 3 is a failure of the tool (report it, do not guess).
   Quote `tool.tool_hash` when you cite a result.

For one function in detail: `python3 -I rtcheck.pyz explain path/to/file.py::Class.method --json`.
```
