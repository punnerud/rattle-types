# rattle: (prices: [text: Money], name: text) -> Money
function Get-Price([hashtable]$prices, [string]$name) {
    if ($prices.ContainsKey($name)) { return $prices[$name] }
    return 0
}

# rattle: (prices: [text: Money], name: text) -> Money
function Get-Sure([hashtable]$prices, [string]$name) {
    return $prices[$name] # want
}
