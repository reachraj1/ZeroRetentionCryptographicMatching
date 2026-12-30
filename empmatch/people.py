"""Reads a data file, normalizes it and turns people into clues."""
import csv, hashlib, random, secrets
from collections import defaultdict
from pathlib import Path
from . import normalize as n
from .clues import make_clues
from .settings import MAX_OWNERS

NICKNAME_FILE = Path(__file__).with_name("nicknames.txt")
NICKNAMES = n.load_nicknames(NICKNAME_FILE.read_text())
NICKNAME_HASH = hashlib.sha256(NICKNAME_FILE.read_bytes()).hexdigest()
CLUE_KINDS = {1: {1, 2, 3, 4, 5, 6}, 2: {3, 5, 6, 7}}
shuffle = random.SystemRandom().shuffle


def normalize_person(row):
    first, last = row.get("first_name", ""), row.get("last_name", "")
    phones = [p for p in dict.fromkeys(n.norm_phone(row.get(f"phone_{i}")) for i in (1, 2)) if p]
    addresses = []
    for i in (1, 2):
        a = n.norm_address(row.get(f"address{i}_line1"), row.get(f"address{i}_line2"), row.get(f"address{i}_zip"))
        if a["house"] or a["street"]:
            addresses.append(a)
    return {"id": row["record_id"], "name": n.norm_name(first, last, NICKNAMES),
            "phones": phones, "addresses": addresses}


def load_people(path):
    people, rejected = [], 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            p = normalize_person(row)
            if p["name"]["first"] and p["name"]["last"] and (p["phones"] or p["addresses"]):
                people.append(p)
            else:
                rejected += 1
    if not people:
        raise SystemExit(f"No usable records in {path}")
    if rejected > 0.05 * (rejected + len(people)):
        raise SystemExit(f"{rejected} records in {path} have no usable name, phone or address. Fix the file first.")
    if len({p["id"] for p in people}) != len(people):
        raise SystemExit(f"{path} has a repeated record_id")
    return people


def group_clues(people, option):
    """Distinct clues in random order: (clue list, owners of each, kind of each)."""
    owners, kinds = defaultdict(list), {}
    for i, p in enumerate(people):
        for clue, kind in make_clues(p["name"], p["phones"], p["addresses"], CLUE_KINDS[option]).items():
            owners[clue].append(i)
            kinds[clue] = kind
    clues = [c for c, o in owners.items() if len(o) <= MAX_OWNERS]
    shuffle(clues)
    return clues, [owners[c] for c in clues], [kinds[c] for c in clues]


def round_up(count, step):
    return -(-count // step) * step


def new_references(count):
    """Random 8 byte codes, all different and none zero."""
    out = set()
    while len(out) < count:
        r = secrets.token_bytes(8)
        if any(r):
            out.add(r)
    out = list(out)
    shuffle(out)
    return out
