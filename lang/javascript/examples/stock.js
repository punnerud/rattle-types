// rattle: (xs: [Money], i: int) -> int
function at(xs, i) {
  if (i < 0 || i >= xs.length) { return -1; }
  return xs[i];
}

// rattle: (xs: [Money]) -> int
function best(xs) {
  let most = 0;
  for (let i = 0; i < xs.length; i++) {
    if (xs[i] > most) { most = xs[i]; }
  }
  return most;
}

// rattle: (xs: [Money]) -> int
function capped(xs) {
  let sum = 0;
  let i = 0;
  while (i < xs.length) {
    if (sum <= 1000000) { sum += xs[i]; }
    i += 1;
  }
  return sum;
}

// rattle: (xs: [Money]) -> int
function last(xs) {
  return xs[xs.length - 1]; // want
}

// rattle: (sum: Money, xs: [Money]) -> int
function mean(sum, xs) {
  return Math.trunc(sum / xs.length); // want
}

if (typeof module !== "undefined") { module.exports = { at, best, capped, last, mean }; }
