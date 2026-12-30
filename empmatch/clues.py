# empmatch/clues.py
import hashlib, struct
import numpy as np
from .normalize import soundex
U = np.uint64

def seeds(label, n):
    return np.array([int.from_bytes(hashlib.sha256(f"{label}/{i}".encode()).digest()[:8], "little")
                     for i in range(n)], dtype=U)

def mix(x):                                # splitmix64, wraps at 64 bits
    x = x + U(0x9E3779B97F4A7C15)
    x = (x ^ (x >> U(30))) * U(0xBF58476D1CE4E5B9)
    x = (x ^ (x >> U(27))) * U(0x94D049BB133111EB)
    return x ^ (x >> U(31))

def pairs(tag, s):                         # "john" becomes _j jo oh hn n_
    s = "_" + s + "_"
    return sorted({f"{tag}:{s[i:i+2]}" for i in range(len(s) - 1)})

def smallest(features, sd):
    x = np.array([int.from_bytes(hashlib.sha256(f.encode()).digest()[:8], "little")
                  for f in features], dtype=U)
    return mix(x[:, None] ^ sd[None, :]).min(axis=0)

TYPO_SEEDS = seeds("empmatch/minhash/v1", 80)

def encode(kind, parts):
    out = b"empmatch/clue/v1" + bytes([kind])
    for p in parts:
        p = p.encode() if isinstance(p, str) else p
        out += struct.pack("<H", len(p)) + p
    return out

def make_clues(name, phones, addresses, kinds, typo=True):
    """Returns {clue bytes: kind}. A clue with any empty part is skipped."""
    f, l, sx = name["first"], name["last"], soundex(name["last"])
    out = {}
    def add(kind, *parts):
        if kind in kinds and all(parts): out[encode(kind, parts)] = kind
    for p in phones:
        add(1, p, f); add(2, p, sx, f[:1]); add(3, f, l, p[-4:]); add(7, p)
    for a in addresses:
        h, s, z = a["house"], a["street"], a["zip5"]
        add(4, f, l, h, z); add(5, f, sx, h, s); add(6, f[:1], sx, h, z)
        if typo and f and l and s and z:
            v = smallest(pairs("f", f) + pairs("l", l) + pairs("a", h + s) + pairs("z", z), TYPO_SEEDS)
            for b in range(16):
                out[encode(32 + b, [v[5*b:5*b+5].astype("<u8").tobytes()])] = 32 + b
    return out
