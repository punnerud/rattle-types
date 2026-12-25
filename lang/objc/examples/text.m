// rattle: (name: text) -> text
NSString *label(NSString *name) {
    return [@"seat " stringByAppendingString:name];
}
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
int rate(int total, int n, NSString *kind) {
    if ([kind isEqualToString:@"group"]) {
        return total / n; // want
    }
    return total;
}
