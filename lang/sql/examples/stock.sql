-- rattle: (xs: [Money], i: int) -> int
create function at(xs int[], i int) returns int language sql immutable
return case when i < 1 or i > cardinality(xs) then -1 else xs[i] end;

-- rattle: (xs: [Money]) -> int
create function first(xs int[]) returns int language sql immutable
return case when cardinality(xs) > 0 then xs[1] else 0 end;

-- rattle: (xs: [Money]) -> int
create function last(xs int[]) returns int language sql immutable
return xs[cardinality(xs)]; -- want

-- rattle: (sum: Money, xs: [Money]) -> int
create function mean(sum int, xs int[]) returns int language sql immutable
return sum / cardinality(xs); -- want
