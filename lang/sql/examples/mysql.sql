-- MySQL and MariaDB. The types are those of rattle.types, as in every language.
delimiter $$

-- rattle: (total: Money, seats: Seats) -> int
create function each_seat(total int, seats int) returns int deterministic
return total div seats$$

-- rattle: (total: Money, people: 0 <= self <= 500) -> int
create function share_of(total int, people int) returns int deterministic
begin
  declare part int default 0;
  if people > 0 then
    set part = each_seat(total, people);
  end if;
  return part;
end$$

-- rattle: (total: Money, people: int) -> int
create function split_bill(total int, people int) returns int deterministic
return total div people$$                                        -- want
