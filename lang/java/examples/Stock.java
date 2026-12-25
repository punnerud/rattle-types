final class Stock {
  // rattle: (xs: [Money], i: int) -> int
  static int at(int[] xs, int i) {
    if (i < 0 || i >= xs.length) { return -1; }
    return xs[i];
  }

  // rattle: (xs: [Money]) -> int
  static int best(int[] xs) {
    int most = 0;
    for (int i = 0; i < xs.length; i++) {
      if (xs[i] > most) { most = xs[i]; }
    }
    return most;
  }

  // rattle: (xs: [Money]) -> int
  static int capped(int[] xs) {
    int sum = 0;
    int i = 0;
    while (i < xs.length) {
      if (sum <= 1000000) { sum += xs[i]; }
      i += 1;
    }
    return sum;
  }

  // rattle: (xs: [Money]) -> int
  static int last(int[] xs) {
    return xs[xs.length - 1]; // want
  }

  // rattle: (sum: Money, xs: [Money]) -> int
  static int mean(int sum, int[] xs) {
    return sum / xs.length; // want
  }
}
