local M = {}

-- rattle: (xs: [Money], i: int) -> int
function M.at(xs, i)
  if i < 1 or i > #xs then return -1 end
  return xs[i]
end

-- rattle: (xs: [Money]) -> int
function M.best(xs)
  local most = 0
  for _, x in ipairs(xs) do
    if x > most then most = x end
  end
  return most
end

-- rattle: (xs: [Money]) -> int
function M.capped(xs)
  local sum = 0
  for i = 1, #xs do
    if sum <= 1000000 then sum = sum + xs[i] end
  end
  return sum
end

-- rattle: (xs: [Money]) -> int
function M.last(xs)
  return xs[#xs] -- want
end

-- rattle: (sum: Money, xs: [Money]) -> int
function M.mean(sum, xs)
  return sum // #xs -- want
end

return M
