#include <algorithm>

struct Trip {
    int seats;
    int used;

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    int each(int total) {
        return total / this->seats;
    }

    // rattle: (this: {seats: 0 <= self <= 500, used: 0 <= self <= 500}, total: 0 <= self <= 1000) -> int
    int empty(int total) {
        return total / this->seats;  // want
    }

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 500
    int left() {
        return std::max(this->seats - this->used, 0);
    }

    // rattle: (this: {seats: 1 <= self <= 500, used: 0 <= self <= 500}) -> 0 <= self <= 100
    int over() {
        return this->seats - 1;  // want
    }
};
