-- rattle: (who: text) -> text
create function label(who text) returns text language sql immutable
return 'seat ' || who;
-- rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
create function rate(total int, n int, kind text) returns int language sql immutable
return case when kind = 'group' then total / n else total end; -- want
