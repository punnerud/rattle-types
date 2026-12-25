1; % a script file with functions, for MATLAB and Octave

% rattle: (xs: [Money], i: int) -> int
function r = at(xs, i)
  if i < 1 || i > numel(xs)
    r = -1;
  else
    r = xs(i);
  end
end

% rattle: (xs: [Money]) -> int
function most = best(xs)
  most = 0;
  for i = 1:numel(xs)
    if xs(i) > most
      most = xs(i);
    end
  end
end

% rattle: (xs: [Money]) -> int
function total = capped(xs)
  total = 0;
  i = 1;
  while i <= numel(xs)
    if total <= 1000000
      total = total + xs(i);
    end
    i = i + 1;
  end
end

% rattle: (xs: [Money]) -> int
function r = last(xs)
  r = xs(numel(xs)); % want
end

% rattle: (total: Money, xs: [Money]) -> int
function r = average(total, xs)
  r = floor(total / numel(xs)); % want
end
