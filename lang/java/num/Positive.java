package num;

/** 1 or more: a count that there is at least one of, a page size. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type self > 0
public record Positive(int v) {
    public static Positive of(int x) {
        return x > 0 ? new Positive(x) : null;
    }
}
