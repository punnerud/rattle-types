-- rattle: (price: Money, off: Percent) -> Money
create function fare(price int, off int) returns int language sql immutable
return price * (100 - off) / 100;

-- rattle: (total: Money, seats: Seats) -> int
create function each(total int, seats int) returns int language sql immutable
return total / seats;

-- rattle: (sold: Count, seats: Seats) -> Percent
create function fill(sold int, seats int) returns int language sql immutable
return case when sold >= seats then 100 else least(sold * 100 / seats, 100) end;

-- rattle: (start: Hour, hours: Count) -> Hour
create function arrival(start int, hours int) returns int language sql immutable
return (start + hours) % 24;

-- rattle: (price: Money, people: int) -> int
create function share(price int, people int) returns int language sql immutable
return case when people > 500 then 0
            else each(fare(price, 50), people) end; -- want

-- rattle: (total: Money, people: int) -> int
create function split(total int, people int) returns int language sql immutable
return total / people; -- want
