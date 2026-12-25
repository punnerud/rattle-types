/* Hand-written samples for compile/prove.py: small functions whose obligations the shared checker's helper
   settles (proved, or moved to a precondition), and two that it leaves unknown. Lowered by cport as they are. */

int add3(int a, int b) {
    return a + b + 3;
}

int scale(int a) {
    if (a < 0) {
        return 0;
    }
    if (a > 1000) {
        return 1000;
    }
    return a * 7 + 1;
}

int rem(int a, int b) {
    if (b <= 0) {
        return 0;
    }
    return a % b;
}

_Bool rising(int n, const int xs[static n]) {
    for (int i = 1; i < n; i++) {
        if (xs[i - 1] >= xs[i]) {
            return 0;
        }
    }
    return 1;
}

int count_steps(int n) {
    int k = 0;
    while (n >= 7) {
        n = n / 7;
        k += 1;
    }
    return k;
}
