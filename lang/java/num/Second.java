package num;

/** 0 to 59. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type 0 <= self && self <= 59
public record Second(int v) {
    public static Second of(int x) {
        return x >= 0 && x <= 59 ? new Second(x) : null;
    }
}
