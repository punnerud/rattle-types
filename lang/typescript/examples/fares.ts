// rattle: (base: Money, off: Percent) -> Money
export function fare(base: number, off: number): number {
  return Math.floor(base * (100 - off) / 100);
}

// rattle: (total: Money, seats: Seats) -> int
export function each(total: number, seats: number): number {
  return Math.trunc(total / seats);
}

// rattle: (sold: int, seats: Seats) -> Percent
export function fill(sold: number, seats: number): number {
  if (sold <= 0) { return 0; }
  if (sold >= seats) { return 100; }
  const p = Math.floor(sold * 100 / seats);
  return p <= 100 ? p : 100;
}

// rattle: (start: Hour, hours: Count) -> Hour
export function arrival(start: number, hours: number): number {
  return (start + hours) % 24;
}

// rattle: (base: Money, people: int) -> int
export function share(base: number, people: number): number {
  if (people > 500) { return 0; }
  return each(fare(base, 50), people); // want
}

// rattle: (total: Money, people: int) -> int
export function split(total: number, people: number): number {
  return Math.trunc(total / people); // want
}
