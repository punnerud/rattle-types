# rattle: (base: Money, off: Percent) -> Money
function fare(base::Int, off::Int)
    div(base * (100 - off), 100)
end

# rattle: (total: Money, seats: Seats) -> int
function each(total::Int, seats::Int)
    total ÷ seats
end

# rattle: (sold: Count, seats: Seats) -> Percent
function fill(sold::Int, seats::Int)
    if sold >= seats
        return 100
    end
    min(sold * 100 ÷ seats, 100)
end

# rattle: (start: Hour, hours: Count) -> Hour
function arrival(start::Int, hours::Int)
    mod(start + hours, 24)
end

# rattle: (base: Money, people: int) -> int
function share(base::Int, people::Int)
    if people > 500
        return 0
    end
    each(fare(base, 50), people) # want
end

# rattle: (total: Money, people: int) -> int
function split(total::Int, people::Int)
    total ÷ people # want
end
