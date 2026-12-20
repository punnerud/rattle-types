"""Run-length coding: pairs of a count (1 to 255) and a byte."""


def pack(data: bytes) -> bytes:
    out = b''
    i = 0
    while i < len(data):
        run = 1
        # The comparison stops at the first false link, so data[i + run] is never past the end.
        while run < 255 and i + run < len(data) and data[i + run] == data[i]:
            run += 1
        out += bytes([run, data[i],])
        i += run
    return out


def unpack(data: bytes) -> bytes:
    if len(data) % 2 != 0:
        raise ValueError

    out = b''
    for i in range(0, len(data), 2):
        count = data[i]
        if count == 0:
            raise ValueError("a run of length zero")
        out += data[i + 1:i + 2] * count
    return out
