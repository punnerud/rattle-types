// Another file: what Holes.calls reaches here is covered because it is called.
package holes;

final class Far {
    static int share(int x) {
        return 100 / x; // want
    }

    static final class Sub {
        static int make(int x) {
            int[] a = new int[x]; // want
            return 0;
        }
    }

    static class Base {
        final int inverse;

        Base(int x) {
            inverse = 1 / x; // want
        }
    }

    static final class Child extends Base {
        final int value;

        Child(int x) {
            super(x);
            value = x % x; // want
        }
    }

    // A condition that no number meets, one that is no condition, and records that do not store what they are given
    //rattle:type self > 0 && self < 1 // want
    record Empty(int v) { }

    //rattle:type self is big // want
    record Words(int v) { }

    //rattle:type self > 0 // want
    record Clamped(int v) {
        Clamped {
            if (v > 0) v = -v;
        }
    }

    //rattle:type self > 0 // want
    record Accessor(int v) {
        public int v() {
            return -v;
        }
    }

    //rattle:type self > 0 // want
    record Text(String v) { }
}
