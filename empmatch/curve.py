# empmatch/curve.py
import hashlib, rbcl

def to_point(run_id, clue):
    return rbcl.crypto_core_ristretto255_from_hash(
        hashlib.sha512(b"empmatch/point/v1" + run_id + clue).digest())

def new_key():        return rbcl.crypto_core_ristretto255_scalar_random()
def scramble(key, p): return rbcl.crypto_scalarmult_ristretto255(key, p)
def unscramble(key, p):
    return rbcl.crypto_scalarmult_ristretto255(rbcl.crypto_core_ristretto255_scalar_invert(key), p)
def padding_point():  return rbcl.crypto_core_ristretto255_random()

def clue_code(run_id, finished_point):     # 16 bytes, what the hub compares
    return hashlib.sha256(b"empmatch/tag/v1" + run_id + finished_point).digest()[:16]
