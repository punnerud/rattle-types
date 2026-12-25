# rattle: (xs: [Money], i: int) -> int
function at(xs::Vector{Int}, i::Int)
    if i < 1 || i > length(xs)
        return -1
    end
    xs[i]
end

# rattle: (xs: [Money]) -> int
function best(xs::Vector{Int})
    most = 0
    for x in xs
        if x > most
            most = x
        end
    end
    most
end

# rattle: (xs: [Money]) -> int
function capped(xs::Vector{Int})
    sum = 0
    i = 1
    while i <= length(xs)
        if sum <= 1000000
            sum += xs[i]
        end
        i += 1
    end
    sum
end

# rattle: (xs: [Money]) -> int
function last(xs::Vector{Int})
    xs[length(xs)] # want
end

# rattle: (sum: Money, xs: [Money]) -> int
function mean(sum::Int, xs::Vector{Int})
    sum ÷ length(xs) # want
end
