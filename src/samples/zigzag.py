def zigzag(n: int, bits: int) -> int:
	"""Signed to unsigned, small magnitudes first. Indented with tabs."""
	return ((n << 1) ^ (n >> (bits - 1))) & ((1 << bits) - 1)


def unzigzag(z: int) -> int:
	return (z >> 1) ^ -(z & 1)
