// rattle: (xs: [Money], i: int) -> int
export function at(xs: number[], i: number): number {
  if (i < 0 || i >= xs.length) { return -1; }
  return xs[i];
}

// rattle: (xs: [Money]) -> int
export function best(xs: number[]): number {
  let most = 0;
  for (let i = 0; i < xs.length; i++) {
    if (xs[i] > most) { most = xs[i]; }
  }
  return most;
}

// rattle: (xs: [Money]) -> int
export function capped(xs: number[]): number {
  let sum = 0;
  let i = 0;
  while (i < xs.length) {
    if (sum <= 1000000) { sum += xs[i]; }
    i += 1;
  }
  return sum;
}

// rattle: (xs: [Money]) -> int
export function last(xs: number[]): number {
  return xs[xs.length - 1]; // want
}

// rattle: (sum: Money, xs: [Money]) -> int
export function mean(sum: number, xs: number[]): number {
  return Math.trunc(sum / xs.length); // want
}
