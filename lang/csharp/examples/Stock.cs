public static class Stock {
  // rattle: (xs: [Money], i: int) -> int
  public static int At(int[] xs, int i) {
    if (i < 0 || i >= xs.Length) { return -1; }
    return xs[i];
  }

  // rattle: (xs: [Money]) -> int
  public static int Best(int[] xs) {
    int most = 0;
    for (int i = 0; i < xs.Length; i++) {
      if (xs[i] > most) { most = xs[i]; }
    }
    return most;
  }

  // rattle: (xs: [Money]) -> int
  public static int Capped(int[] xs) {
    int sum = 0;
    int i = 0;
    while (i < xs.Length) {
      if (sum <= 1000000) { sum += xs[i]; }
      i += 1;
    }
    return sum;
  }

  // rattle: (xs: [Money]) -> int
  public static int Last(int[] xs) {
    return xs[xs.Length - 1]; // want
  }

  // rattle: (sum: Money, xs: [Money]) -> int
  public static int Mean(int sum, int[] xs) {
    return sum / xs.Length; // want
  }
}
