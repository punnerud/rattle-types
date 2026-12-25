# rattle: (name: text) -> text
sub label {
    my ($name) = @_;
    return "seat " . $name;
}
# rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
sub rate {
    my ($total, $n, $kind) = @_;
    if ($kind eq "group") {
        return int($total / $n); # want
    }
    return $total;
}
