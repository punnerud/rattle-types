-- SQLite has no functions in SQL, so a named query is one. Its parameters get the types.
-- A division by 0 gives NULL there, and a number that is too large becomes a fraction, both without a word.

-- rattle: (total: Money, seats: Seats) -> int
-- name: each_seat
select :total / :seats;

-- rattle: (sold: Count, seats: Seats) -> Percent
-- name: fill
select case when :sold >= :seats then 100 else min(:sold * 100 / :seats, 100) end;

-- rattle: (total: Money, people: int) -> int
-- name: split_bill
select :total / :people;                                          -- want
