# rattle: (prices: [text: Money], name: text) -> Money
function price(prices::Dict{String,Int}, name::String)
    if haskey(prices, name)
        return prices[name]
    end
    return get(prices, "other", 0)
end

# rattle: (prices: [text: Money], name: text) -> Money
function sure(prices::Dict{String,Int}, name::String)
    return prices[name] # want
end
