package body Fares is

   -- rattle: (base: Money, off: Percent) -> Money
   function Fare (Base, Off : Integer) return Integer is
   begin
      return Base * (100 - Off) / 100;
   end Fare;

   -- rattle: (total: Money, seats: Seats) -> int
   function Each (Total, Seats : Integer) return Integer is
   begin
      return Total / Seats;
   end Each;

   -- rattle: (sold: Count, seats: Seats) -> Percent
   function Fill (Sold, Seats : Integer) return Integer is
   begin
      if Sold >= Seats then
         return 100;
      end if;
      return Integer'Min (Sold * 100 / Seats, 100);
   end Fill;

   -- rattle: (start: Hour, hours: Count) -> Hour
   function Arrival (Start, Hours : Integer) return Integer is
   begin
      return (Start + Hours) mod 24;
   end Arrival;

   -- rattle: (base: Money, people: int) -> int
   function Share (Base, People : Integer) return Integer is
   begin
      if People > 500 then
         return 0;
      end if;
      return Each (Fare (Base, 50), People); -- want
   end Share;

   -- rattle: (total: Money, people: int) -> int
   function Split (Total, People : Integer) return Integer is
   begin
      return Total / People; -- want
   end Split;

end Fares;
