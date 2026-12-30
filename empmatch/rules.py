"""The match rules, written plainly. Option 2 runs its rules inside the joint
scoring program; the version here is only for tests and the demo report."""
from collections import defaultdict
from .people import group_clues
from .sketch import sketch, tag

LIKELY, REVIEW = "LIKELY", "REVIEW"
EVIDENCE = {1: "phone and first name", 2: "phone and last name sound", 3: "name and last 4 of phone",
            4: "name, house number and ZIP", 5: "first name, house number and street",
            6: "initial, last name sound, house number and ZIP"}


def option1_level(kinds):
    main = {k for k in kinds if k < 32}
    typo = len({k for k in kinds if k >= 32})
    if 4 in main or {1, 2} <= main or {1, 6} <= main:
        return LIKELY
    if main & {1, 2, 3, 5} or (6 in main and typo >= 4) or typo >= 9:
        return REVIEW
    return None


def option1_evidence(kinds):
    typo = len({k for k in kinds if k >= 32})
    words = [EVIDENCE[k] for k in sorted(kinds) if k < 32]
    return "; ".join(words + ([f"{typo} typo clues"] if typo else []))


def _bits(a, b): return bin(a ^ b).count("1")


def option2_level(a, b):
    P = bool(set(a["phones"]) & set(b["phones"]))
    distance = _bits(sketch("first", a["name"]["first"]), sketch("first", b["name"]["first"]))
    F, S = distance <= 40, distance <= 16
    L = _bits(sketch("last", a["name"]["last"]), sketch("last", b["name"]["last"])) <= 40
    I = a["name"]["first"][:1] == b["name"]["first"][:1]
    A = any(x["house"] and x["house"] == y["house"] and
            ((x["zip5"] and x["zip5"] == y["zip5"]) or
             (x["street"] and y["street"] and
              _bits(sketch("street", x["street"]), sketch("street", y["street"])) <= 44))
            for x in a["addresses"] for y in b["addresses"])
    if (F and P and (L or A)) or (S and L and A):
        return LIKELY
    if (F and P) or (F and L and A) or (P and L and I):
        return REVIEW
    return None


def unprotected_answer(option, employees, users):
    """What the same rules give with no encryption at all: {(employee id, user id): level}."""
    ec, eo, ek = group_clues(employees, option)
    uc, uo, _ = group_clues(users, option)
    where = {c: i for i, c in enumerate(uc)}
    seen = defaultdict(set)
    for c, owners, kind in zip(ec, eo, ek):
        if c in where:
            for e in owners:
                for u in uo[where[c]]:
                    seen[e, u].add(kind)
    out = {}
    for (e, u), kinds in seen.items():
        level = option1_level(kinds) if option == 1 else option2_level(employees[e], users[u])
        if level:
            out[employees[e]["id"], users[u]["id"]] = level
    return out
