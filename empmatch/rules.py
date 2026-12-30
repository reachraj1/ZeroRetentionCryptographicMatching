"""The match rules, written plainly."""
from collections import defaultdict
from .people import group_clues

LIKELY, REVIEW = "LIKELY", "REVIEW"
EVIDENCE = {1: "phone and first name", 2: "phone and last name sound", 3: "name and last 4 of phone",
            4: "name, house number and ZIP", 5: "first name, house number and street",
            6: "initial, last name sound, house number and ZIP"}


def match_level(kinds):
    main = {k for k in kinds if k < 32}
    typo = len({k for k in kinds if k >= 32})
    if 4 in main or {1, 2} <= main or {1, 6} <= main:
        return LIKELY
    if main & {1, 2, 3, 5} or (6 in main and typo >= 4) or typo >= 9:
        return REVIEW
    return None


def match_evidence(kinds):
    typo = len({k for k in kinds if k >= 32})
    words = [EVIDENCE[k] for k in sorted(kinds) if k < 32]
    return "; ".join(words + ([f"{typo} typo clues"] if typo else []))


def unprotected_answer(employees, users):
    """What the same rules give with no encryption at all: {(employee id, user id): level}.
    Only for tests and the demo report."""
    ec, eo, ek = group_clues(employees)
    uc, uo, _ = group_clues(users)
    where = {c: i for i, c in enumerate(uc)}
    seen = defaultdict(set)
    for c, owners, kind in zip(ec, eo, ek):
        if c in where:
            for e in owners:
                for u in uo[where[c]]:
                    seen[e, u].add(kind)
    out = {}
    for (e, u), kinds in seen.items():
        level = match_level(kinds)
        if level:
            out[employees[e]["id"], users[u]["id"]] = level
    return out
