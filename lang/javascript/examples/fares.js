// rattle: (base: Money, off: Percent) -> Money
function fare(base, off) {
  return Math.floor(base * (100 - off) / 100);
}

// rattle: (total: Money, seats: Seats) -> int
function each(total, seats) {
  return Math.trunc(total / seats);
}

// rattle: (sold: int, seats: Seats) -> Percent
function fill(sold, seats) {
  if (sold <= 0) { return 0; }
  if (sold >= seats) { return 100; }
  const p = Math.floor(sold * 100 / seats);
  return p <= 100 ? p : 100;
}

// rattle: (start: Hour, hours: Count) -> Hour
function arrival(start, hours) {
  return (start + hours) % 24;
}

// rattle: (base: Money, people: int) -> int
function share(base, people) {
  if (people > 500) { return 0; }
  return each(fare(base, 50), people); // want
}

// rattle: (total: Money, people: int) -> int
function split(total, people) {
  return Math.trunc(total / people); // want
}

if (typeof module !== "undefined") { module.exports = { fare, each, fill, arrival, share, split }; }
