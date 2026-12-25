use strict; use warnings;

# rattle: (xs: [Money], i: int) -> int
sub at {
    my ($xs, $i) = @_;
    if ($i < 0 || $i >= scalar(@$xs)) { return -1; }
    return $xs->[$i];
}

# rattle: (xs: [Money]) -> int
sub best {
    my ($xs) = @_;
    my $most = 0;
    foreach my $x (@$xs) {
        if ($x > $most) { $most = $x; }
    }
    return $most;
}

# rattle: (xs: [Money]) -> int
sub capped {
    my ($xs) = @_;
    my $sum = 0;
    for (my $i = 0; $i < scalar(@$xs); $i++) {
        if ($sum <= 1000000) { $sum += $xs->[$i]; }
    }
    return $sum;
}

# rattle: (xs: [Money]) -> int
sub last_one {
    my ($xs) = @_;
    return $xs->[scalar(@$xs) - 1]; # want
}

# rattle: (sum: Money, xs: [Money]) -> int
sub mean {
    my ($sum, $xs) = @_;
    return int($sum / scalar(@$xs)); # want
}
1;
