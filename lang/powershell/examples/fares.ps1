# rattle: (base: Money, off: Percent) -> Money
function Get-Fare([int]$base, [int]$off) {
    return [math]::Floor($base * (100 - $off) / 100)
}

# rattle: (total: Money, seats: Seats) -> int
function Get-Each([int]$total, [int]$seats) {
    return [math]::Truncate($total / $seats)
}

# rattle: (sold: Count, seats: Seats) -> Percent
function Get-Fill([int]$sold, [int]$seats) {
    if ($sold -ge $seats) { return 100 }
    $p = [math]::Floor($sold * 100 / $seats)
    if ($p -le 100) { return $p }
    return 100
}

# rattle: (start: Hour, hours: Count) -> Hour
function Get-Arrival([int]$start, [int]$hours) {
    return ($start + $hours) % 24
}

# rattle: (base: Money, people: int) -> int
function Get-Share([int]$base, [int]$people) {
    if ($people -gt 500) { return 0 }
    $half = Get-Fare $base 50
    return Get-Each $half $people # want
}

# rattle: (total: Money, people: int) -> int
function Get-Split([int]$total, [int]$people) {
    return [math]::Truncate($total / $people) # want
}
