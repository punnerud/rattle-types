# C

```sh
rtcheck check src/File.c
```

Needs: clang (`RTCHECK_CLANG`). If it is missing, the answer is `language tool missing` and not a result.

Checked: index, division, shift, signed overflow and null. Each place gets a proof plan (or, with `--antt`, a proof that Rattle's proof checker accepted), the reason
why there is none, or the condition that callers must meet. A file is read alone, so a type from another file is not known; a
function that uses something outside what the adapter reads is listed with the reason and has no result.

**Not there yet:** Rattle types of your own, a check inside the ordinary build, `merge-check`, and covering a function as a
whole with everything it calls. [Go](../go/README.md) has them, and the shared parts (`shared/refine.py`) are made for all.

The adapter is [`cport/`](../../src/cport/README.md).
