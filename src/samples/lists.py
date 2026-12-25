"""Lists that are changed in place."""

def insertion_sort(xs: list[int]) -> list[int]:
  a = xs[:]                      # never change the caller's list
  for i in range(1, len(a)):
    x = a[i]
    j = i - 1
    while j >= 0 and a[j] > x:
      a[j + 1] = a[j]
      j -= 1
    a[j + 1] = x
  return a


def sieve(n: int) -> list[int]:
  """The primes below n."""
  flags = [True] * n
  out: list[int] = []
  for i in range(2, n):
    if not flags[i]: continue
    out.append(i)
    for k in range(i * i, n, i):
      flags[k] = False
  return out


def histogram(data: bytes, buckets: int) -> list[int]:
  counts = [0] * buckets
  for b in data:
    counts[b % buckets] += 1
  return counts


def median_of_three(a: int, b: int, c: int) -> int:
  # chained comparisons, each operand once
  if a <= b <= c or c <= b <= a: return b
  elif b <= a <= c or c <= a <= b: return a
  else: return c


def first_nonempty(a: bytes, b: bytes) -> bytes:
  return a or b or b"\x00none"
