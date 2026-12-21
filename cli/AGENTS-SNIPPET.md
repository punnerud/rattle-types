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

## Several agents on one code base

Paste this second block into the instructions of every agent that **changes** code in a repository that other agents
change too. Set `RTCHECK_AGENT` to a label that is yours alone (or `git config rtcheck.agent LABEL` in your working
tree).

```
## Working beside other agents with rtcheck

The tool compares functions, interfaces and the reads between them, not lines of text. It never runs code, never
checks out, never commits.

1. BEFORE you edit: claim what you will change.

       python3 -I rtcheck.pyz claim PATH::FUNCTION [PATH ...] --interface stays|changes --intent "one line" --json

   `--interface changes` if you will change parameters, defaults, decorators, declared types, what a function
   returns, a module-level value or a class's bases; `stays` if only bodies change. Then `git add` and commit the
   file it wrote under `.rtcheck/claims/` and push it, so that others see it.
   - exit 1, `refused`: somebody holds the same function (`write`), or one of you will change an interface that
     the other's functions read (`dependency`). Do NOT start. Pick other work, or agree with the agent named in
     `collisions[].agent`. Use --force only when that agent has agreed.
   - `possible`, `cannot tell`: written, with a warning. Read the edges that are listed before you start.

2. BEFORE you commit: `python3 -I rtcheck.pyz impact --json` (or `--staged`).
   - `written`: the functions you changed. If one is not in your claim, claim it or take it out.
   - `interfaces[].readers` with `written_in_this_change: false`: code that reads an interface you changed and
     that you did not update. Update each one, or put the interface back.
   - `rechecked.worse`, `call_sites`: an obligation that had a plan and has none now, or a call that breaks a
     condition its callee needs. Fix it or say in the commit message why it is accepted.
   - `interfaces[].cannot_tell`: places that MAY read what you changed through something the tool cannot resolve.
     Look at each by hand; do not report "no impact".
   `python3 -I rtcheck.pyz guard` does the same check as one exit status (1 = blocked, with `reasons[].do`); a
   pre-commit hook may run it for you.

3. BEFORE you merge or open a pull request: `python3 -I rtcheck.pyz merge-check --into <target> --json`.
   - `write_conflicts`: you and the target both changed the same function. One of you must redo the change on top
     of the other's, even where git merges the lines.
   - `dependency_conflicts`: one side changed an interface, the other wrote code that reads it. git merges this
     without complaint and the result is wrong. Adapt the reader to the new interface (or the reverse), then run
     merge-check again.
   - `semantic.worse`, `semantic.call_sites`: only the merge result has the problem. Fix it on your branch after
     merging the target in.
   - `semantic.state: "not checked"`: git cannot merge the text. Resolve that first, then run it again.
   - `cannot_tell`: neither a conflict nor a clearance. Read the listed reader.

4. AFTER your work is merged: `python3 -I rtcheck.pyz release --all`, and commit the change of `.rtcheck/claims/`.

What "no conflict found" does not cover: a function that keeps its signature and returns other values, calls
through objects of unknown class, getattr and other reflection, files that are not Python, and what tests expect.
Run the tests. Never write "verified not to collide"; write "rtcheck found no write, dependency or semantic
conflict (tool <tool_hash>)" and list every `cannot tell`.
```
