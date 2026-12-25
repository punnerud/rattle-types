const std = @import("std");
// rattle: (name: text) -> text
fn label(name: []const u8) []const u8 {
    return name;
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
fn rate(total: i64, n: i64, kind: []const u8) i64 {
    if (std.mem.eql(u8, kind, "group")) {
        return @divTrunc(total, n); // want
    }
    return total;
}
