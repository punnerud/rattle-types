% rattle: (name: text) -> text
function out = label(name)
  out = "seat " + name;
end
% rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function out = rate(total, n, kind)
  if strcmp(kind, "group")
    out = fix(total / n); % want
    return
  end
  out = total;
end
