unit fares;

{$mode objfpc}

interface

function Fare(base, off: Integer): Integer;
function Each(total, seats: Integer): Integer;
function Fill(sold, seats: Integer): Integer;
function Arrival(start, hours: Integer): Integer;
function Share(base, people: Integer): Integer;
function Split(total, people: Integer): Integer;

implementation

// rattle: (base: Money, off: Percent) -> Money
function Fare(base, off: Integer): Integer;
begin
  Result := base * (100 - off) div 100;
end;

// rattle: (total: Money, seats: Seats) -> int
function Each(total, seats: Integer): Integer;
begin
  Result := total div seats;
end;

// rattle: (sold: Count, seats: Seats) -> Percent
function Fill(sold, seats: Integer): Integer;
begin
  if sold >= seats then
    Result := 100
  else
    Result := Min(sold * 100 div seats, 100);
end;

// rattle: (start: Hour, hours: Count) -> Hour
function Arrival(start, hours: Integer): Integer;
begin
  Result := (start + hours) mod 24;
end;

// rattle: (base: Money, people: int) -> int
function Share(base, people: Integer): Integer;
begin
  Result := 0;
  if people <= 500 then
    Result := Each(Fare(base, 50), people); // want
end;

// rattle: (total: Money, people: int) -> int
function Split(total, people: Integer): Integer;
begin
  Result := total div people; // want
end;

end.
