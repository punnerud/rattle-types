unit text;
interface
implementation
// rattle: (name: text) -> text
function label_(name: string): string;
begin
  Result := 'seat ' + name;
end;
// rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function rate(total: integer; n: integer; kind: string): integer;
begin
  if kind = 'group' then
    Result := total div n // want
  else
    Result := total;
end;
end.
