# empmatch/record.py
import secrets
from .sketch import sketch, tag

def build_record(name, phones, addresses):
    """736 bits as one number. Bit 0 is the first bit of phone 1."""
    out, used = 0, 0
    def put(value, nbits):                 # value None means the field is missing
        nonlocal out, used
        out |= (secrets.randbits(nbits) if value is None else value) << used
        used += nbits
    f, l = name["first"], name["last"]
    for i in range(2):
        put(tag("phone", phones[i], 40) if i < len(phones) else None, 40)
    put(sketch("first", f) if f else None, 128)
    put(sketch("last", l) if l else None, 128)
    put(tag("initial", f[:1], 16) if f else None, 16)
    for i in range(2):
        a = addresses[i] if i < len(addresses) else {"street": "", "house": "", "zip5": ""}
        put(sketch("street", a["street"]) if a["street"] else None, 128)
        put(tag("house", a["house"], 32) if a["house"] else None, 32)
        put(tag("zip", a["zip5"], 32) if a["zip5"] else None, 32)
    return out                             # used == 736

def split(value, nbytes):                  # two pieces, each random on its own
    one = secrets.token_bytes(nbytes)
    whole = value.to_bytes(nbytes, "little") if isinstance(value, int) else value
    return one, bytes(a ^ b for a, b in zip(one, whole))
