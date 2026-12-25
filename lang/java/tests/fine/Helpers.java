// Another file, with no type of its own: covered because Fine calls it.
package fine;

final class Helpers {
    static int inverse(int x) {
        return x == 0 ? 0 : 1000 / x;
    }

    static int sum(int... xs) {
        if (xs == null) return 0;       // sum((int[]) null) is Java too
        int s = 0;
        for (int x : xs) s += x;
        return s;
    }

    // Nothing asks for this one, so it may do what it likes
    static int careless(int x) {
        return 1 / x;
    }
}
