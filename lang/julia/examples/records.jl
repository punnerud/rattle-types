# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
function fa(seat::Seat)::Int
    return div(seat.price, seat.count)
end
# rattle: (seat: {price: int, count: int}) -> int
function fb(seat::Seat)::Int
    return div(seat.price, seat.count) # want
end
# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
function fc(seat::Seat)::Int # want
    seat.count = 0
    return div(seat.price, seat.count)
end
# rattle: (seat: {price: 0 <= self <= 1000, count: 1 <= self <= 10}) -> int
function fd(seat::Seat)::Int
    return fa(seat)
end
