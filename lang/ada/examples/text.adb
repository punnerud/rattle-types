-- rattle: (name: text) -> text
function Label (Name : String) return String is
begin
   return "seat " & Name;
end Label;
-- rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function Rate (Total : Integer; N : Integer; Kind : String) return Integer is
begin
   if Kind = "group" then
      return Total / N; -- want
   end if;
   return Total;
end Rate;
