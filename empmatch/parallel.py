"""Curve work spread over every CPU core."""
import multiprocessing as mp, os
import rbcl
from .curve import clue_code, scramble, to_point

SMALL = 4_000


def _hash_scramble(job):
    run_id, key, clues = job
    return [scramble(key, to_point(run_id, c)) for c in clues]


def _scramble(job):
    key, points = job
    return [scramble(key, p) for p in points]


def _codes(job):
    run_id, inverse, points = job
    return [clue_code(run_id, scramble(inverse, p)) for p in points]


def _spread(work, fixed, items):
    cores = os.cpu_count() or 1
    if len(items) < SMALL or cores == 1:
        return work((*fixed, items))
    size = max(1_000, len(items) // (cores * 4))
    jobs = [(*fixed, items[i:i + size]) for i in range(0, len(items), size)]
    with mp.get_context("spawn").Pool(cores) as pool:
        return [x for part in pool.map(work, jobs, chunksize=1) for x in part]


def scramble_clues(run_id, key, clues):  return _spread(_hash_scramble, (run_id, key), clues)
def scramble_points(key, points):        return _spread(_scramble, (key,), points)
def finish_codes(run_id, key, points):
    return _spread(_codes, (run_id, rbcl.crypto_core_ristretto255_scalar_invert(key)), points)


def check_points(points):
    """Refuses a list with a broken or repeated value."""
    if len(set(points)) != len(points):
        raise ValueError("DUPLICATE_POINT")
    if not all(rbcl.crypto_core_ristretto255_is_valid_point(p) for p in points):
        raise ValueError("BAD_POINT")
