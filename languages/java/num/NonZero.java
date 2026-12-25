package num;

/** Any int but 0: what a divisor has to be. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type self != 0
public record NonZero(int v) {
    public static NonZero of(int x) {
        return x != 0 ? new NonZero(x) : null;
    }
}
