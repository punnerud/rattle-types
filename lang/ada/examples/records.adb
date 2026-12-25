package body records is
   -- rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
   function fa(seat : TSeat) return Integer is
   begin
      return seat.price / seat.count;
   end fa;
   -- rattle: (seat: {price: int, count: int}) -> int
   function fb(seat : TSeat) return Integer is
   begin
      return seat.price / seat.count; -- want
   end fb;
   -- rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
   function fd(seat : TSeat) return Integer is
   begin
      return fa(seat);
   end fd;
   -- rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
   function fc(seat : in out TSeat) return Integer is -- want
   begin
      seat.count := 0;
      return seat.price / seat.count;
   end fc;
end records;
