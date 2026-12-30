# empmatch/sketch.py
import hashlib
from .clues import seeds, pairs, smallest, U
SEEDS = {f: seeds(f"empmatch/sketch/v1/{f}", 128) for f in ("first", "last", "street")}

def sketch(field, s):                      # 128 bits; similar text gives similar bits
    low = smallest(pairs(field, s), SEEDS[field]) & U(1)
    return sum(int(b) << i for i, b in enumerate(low))

def tag(label, s, nbits):                  # equal text gives equal bits
    d = hashlib.sha256(f"empmatch/eq/v1/{label}/{s}".encode()).digest()
    return int.from_bytes(d[:8], "little") & ((1 << nbits) - 1)
