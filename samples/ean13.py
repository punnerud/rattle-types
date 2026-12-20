# EAN-13: twelve digits and a check digit that makes the weighted sum a multiple of ten.

def check_digit(digits: list[int]) -> int:
    if len(digits) != 12:
        raise ValueError("twelve digits are needed")
    total = 0
    for i in range(12):
        d = digits[i]
        if not 0 <= d <= 9: raise ValueError("not a digit")
        total += d * (3 if i % 2 else 1)    # weights 1, 3, 1, 3, ..
    return (-total) % 10                    # floor modulo: never negative


def valid(code: list[int]) -> bool:
    return len(code) == 13 and check_digit(code[:-1]) == code[-1]
