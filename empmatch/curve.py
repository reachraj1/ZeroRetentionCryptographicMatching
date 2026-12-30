# empmatch/curve.py
import hashlib, rbcl

def to_point(run_id, clue):
    return rbcl.crypto_core_ristretto255_from_hash(
        hashlib.sha512(b"empmatch/point/v1" + run_id + clue).digest())

def new_key():        return rbcl.crypto_core_ristretto255_scalar_random()
def scramble(key, p): return rbcl.crypto_scalarmult_ristretto255(key, p)
def padding_point():  return rbcl.crypto_core_ristretto255_random()
