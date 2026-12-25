package num;

/** A TCP or UDP port that can be named. {@code of} tests a number from outside: it gives null if the number is not one. */
//rattle:type 1 <= self && self <= 65535
public record Port(int v) {
    public static Port of(int x) {
        return x >= 1 && x <= 65535 ? new Port(x) : null;
    }
}
