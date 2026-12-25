1; % a script file with functions, for MATLAB and Octave

% rattle: (base: Money, off: Percent) -> Money
function r = fare(base, off)
  r = floor(base * (100 - off) / 100);
end

% rattle: (total: Money, seats: Seats) -> int
function r = each(total, seats)
  r = floor(total / seats);
end

% rattle: (sold: Count, seats: Seats) -> Percent
function r = fill_rate(sold, seats)
  if sold >= seats
    r = 100;
    return;
  end
  r = min(floor(sold * 100 / seats), 100);
end

% rattle: (start: Hour, hours: Count) -> Hour
function r = arrival(start, hours)
  r = mod(start + hours, 24);
end

% rattle: (base: Money, people: int) -> int
function r = share(base, people)
  if people > 500
    r = 0;
  else
    r = each(fare(base, 50), people); % want
  end
end

% rattle: (total: Money, people: int) -> int
function r = split(total, people)
  r = floor(total / people); % want
end
