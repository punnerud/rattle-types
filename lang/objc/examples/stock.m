#import <Foundation/Foundation.h>

// rattle: (xs: [Money; n], n: Count, i: int) -> int
int at(const int *xs, int n, int i) {
  if (i < 0 || i >= n) { return -1; }
  return xs[i];
}

// rattle: (xs: [Money; n], n: Count) -> int
int best(const int *xs, int n) {
  int most = 0;
  for (int i = 0; i < n; i++) {
    if (xs[i] > most) { most = xs[i]; }
  }
  return most;
}

// rattle: (xs: [Money; n], n: Count) -> int
int capped(const int *xs, int n) {
  int sum = 0;
  int i = 0;
  while (i < n) {
    if (sum <= 1000000) { sum += xs[i]; }
    i += 1;
  }
  return sum;
}

// rattle: (xs: [Money; n], n: Count) -> int
int last(const int *xs, int n) {
  return xs[n - 1]; // want
}

// rattle: (sum: Money, xs: [Money; n], n: Count) -> int
int mean(int sum, const int *xs, int n) {
  return sum / n; // want
}
