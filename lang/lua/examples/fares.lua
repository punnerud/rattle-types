local M = {}

-- rattle: (base: Money, off: Percent) -> Money
function M.fare(base, off)
  return base * (100 - off) // 100
end

-- rattle: (total: Money, seats: Seats) -> int
function M.each(total, seats)
  return total // seats
end

-- rattle: (sold: Count, seats: Seats) -> Percent
function M.fill(sold, seats)
  if sold >= seats then return 100 end
  local p = sold * 100 // seats
  if p <= 100 then return p end
  return 100
end

-- rattle: (start: Hour, hours: Count) -> Hour
function M.arrival(start, hours)
  return (start + hours) % 24
end

-- rattle: (base: Money, people: int) -> int
function M.share(base, people)
  if people > 500 then return 0 end
  return M.each(M.fare(base, 50), people) -- want
end

-- rattle: (total: Money, people: int) -> int
function M.split(total, people)
  return total // people -- want
end

return M
