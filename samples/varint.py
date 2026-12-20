"""LEB128 variable-length integers: seven bits a byte, the low ones first."""


def encode(n: int) -> bytes:
    """The shortest varint of n, which may be any natural number."""
    if n < 0:
        raise ValueError("a varint has no sign")
    out: list[int] = []
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)   # more follows
        n >>= 7
    out.append(n)
    return bytes(out)


def size(data: bytes, pos: int) -> int:
    """How many bytes the varint at pos has."""
    k = 0
    while data[pos + k] & 0x80:  # IndexError if it is cut short
        k += 1
    return k + 1


def decode(data: bytes, pos: int) -> int:
    value = 0
    end = pos + size(data, pos)
    for i in range(pos, end):
        # each byte holds the next seven bits
        value |= (data[i] & 0x7F) << 7 * (i - pos)
    return value
