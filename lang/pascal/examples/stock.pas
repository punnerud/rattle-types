unit stock;

{$mode objfpc}

interface

function At(const xs: array of Integer; i: Integer): Integer;
function Best(const xs: array of Integer): Integer;
function Capped(const xs: array of Integer): Integer;
function Last(const xs: array of Integer): Integer;
function Mean(total: Integer; const xs: array of Integer): Integer;

implementation

// rattle: (xs: [Money], i: int) -> int
function At(const xs: array of Integer; i: Integer): Integer;
begin
  Result := -1;
  if (i >= 0) and (i < Length(xs)) then
    Result := xs[i];
end;

// rattle: (xs: [Money]) -> int
function Best(const xs: array of Integer): Integer;
var
  i: Integer;
begin
  Result := 0;
  for i := 0 to High(xs) do
    if xs[i] > Result then
      Result := xs[i];
end;

// rattle: (xs: [Money]) -> int
function Capped(const xs: array of Integer): Integer;
var
  i: Integer;
begin
  Result := 0;
  i := 0;
  while i < Length(xs) do
  begin
    if Result <= 1000000 then
      Result := Result + xs[i];
    i := i + 1;
  end;
end;

// rattle: (xs: [Money]) -> int
function Last(const xs: array of Integer): Integer;
begin
  Result := xs[Length(xs) - 1]; // want
end;

// rattle: (total: Money, xs: [Money]) -> int
function Mean(total: Integer; const xs: array of Integer): Integer;
begin
  Result := total div Length(xs); // want
end;

end.
