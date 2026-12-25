# rattle: (name: text) -> text
function label(name::String)::String
    return "seat " * name
end
# rattle: (total: 0 <= self <= 1000, n: int, kind: text) -> int
function rate(total::Int, n::Int, kind::String)::Int
    if kind == "group"
        return div(total, n) # want
    end
    return total
end
