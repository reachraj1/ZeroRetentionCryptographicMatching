# empmatch/pairs_io.py   (same code on the hub and the second operator)
import hashlib, hmac

def field(piece, start, nbits):
    return (int.from_bytes(piece, "little") >> start) & ((1 << nbits) - 1)

def difference(company_piece, exchange_piece):
    """1,200 bits: every comparison the scoring program needs, in its reading order."""
    c, x, out, used = company_piece, exchange_piece, 0, 0
    spans  = [(40*i, 40*j, 40) for i in range(2) for j in range(2)]              # phones
    spans += [(80, 80, 272)]                                                     # names, initial
    spans += [(352 + 192*i, 352 + 192*j, 192) for i in range(2) for j in range(2)]  # addresses
    for a, b, n in spans:
        out |= (field(c, a, n) ^ field(x, b, n)) << used
        used += n
    return out

def write_batch(f, differences, hide_flagged, hide_likely):
    """One line per bit position. Bit i of the number on a line belongs to pair i."""
    columns = [bin(d | (1 << 1200))[3:][::-1] for d in differences]
    for row in range(1200):
        f.write(str(int("".join(c[row] for c in reversed(columns)), 2)) + "\n")
    f.write(f"{hide_flagged}\n{hide_likely}\n")

def answer_row(pad_key, index, flagged, likely, company_ref, exchange_ref):
    """17 bytes. flagged and likely are this server's halves (0 or 1)."""
    body = bytes([flagged | likely << 1]) + (company_ref + exchange_ref if flagged else bytes(16))
    pad = hmac.new(pad_key, index.to_bytes(8, "little"), hashlib.sha256).digest()
    return bytes(a ^ b for a, b in zip(body, pad))
