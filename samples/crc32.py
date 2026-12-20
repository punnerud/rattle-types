"""CRC-32 (IEEE 802.3), one bit at a time."""

def crc32(data: bytes, crc: int) -> int:
    '''Continues from crc, which is 0 at the start, as zlib.crc32 does.'''
    crc = (crc ^ 0xffff_ffff) & 0xffff_ffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if (crc & 1):
                crc = (crc >> 1) ^ 0xEDB88320
            else:
                crc >>= 1
    return crc ^ 0xffff_ffff
