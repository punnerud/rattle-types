#include <map>
#include <string>

// rattle: (prices: [text: Money], name: text) -> Money
int price(const std::map<std::string, int>& prices, const std::string& name) {
    if (prices.contains(name)) { return prices.at(name); }
    return 0;
}

// rattle: (prices: [text: Money], name: text) -> Money
int sure(const std::map<std::string, int>& prices, const std::string& name) {
    return prices.at(name); // want
}
