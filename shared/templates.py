"""Templates for loop facts: shapes that often hold at every turn of a loop. Each gives candidates only. check.py
screens them with the helper, states for each one that it holds before the loop and that a turn keeps it, and AnTT
must accept both before anything rests on it. DESIGN.md section 11.5.

They come after the simple shapes that milestone A tries (a number against its start value, 0, 1 and -1, against each
length, and against each other number), in this order:

  1. strict bounds by a length         i < len(xs), and -len(xs) <= i: an index from the end
  2. the same with a gap               i <= len(xs) - 1 is 1.; i + 1 <= len(xs) - 1, for a look ahead by one
  3. two numbers that move together    i + j == their sum at the start (two ends closing in); i < j
  4. a number that follows the count   i == start - turns, i == start + 2 * turns, i == start - 2 * turns
  5. a start that bounds from far      start - turns <= i <= start + turns
"""


def candidates(known, sizes, counters):
    """known: (the number at the top of a turn, its value before the loop); sizes: lengths; counters: turns so far."""
    out = []
    for y, t in known:
        out += [("le", y - n + 1) for n in sizes if n != y]
        out += [("le", -n - y) for n in sizes if n != y]
    for y, t in known:
        out += [("le", y - n + 2) for n in sizes if n != y]
    for i, (a, t) in enumerate(known[:6]):
        for b, u in known[i + 1:6]:
            out += [("eq", a + b - t - u), ("le", a - b + 1), ("le", b - a + 1)]
    for y, t in known:
        for k in counters:
            if k != y:
                out += [("eq", y - t + k), ("eq", y - t - k * 2), ("eq", y - t + k * 2), ("le", y - t - k), ("le", t - y - k)]
    return out
