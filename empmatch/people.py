"""Reads a data file, normalizes it and turns people into clues."""
import csv, hashlib, io, random, secrets
from collections import defaultdict
from pathlib import Path
from . import normalize as n
from .clues import make_clues
from .settings import MAX_OWNERS

NICKNAME_FILE = Path(__file__).with_name("nicknames.txt")
NICKNAMES = n.load_nicknames(NICKNAME_FILE.read_text())
NICKNAME_HASH = hashlib.sha256(NICKNAME_FILE.read_bytes()).hexdigest()
REQUIRED = ("record_id", "first_name", "last_name")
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


class FileProblem(ValueError):
    """A data file can't be used. The message says why."""


def parse_people(data, name):
    """Reads the bytes of a CSV file. `name` is only used in messages."""
    try:
        lines = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        missing = [c for c in REQUIRED if c not in (lines.fieldnames or [])]
        if missing:
            raise FileProblem(f"{name} has no column called {' or '.join(missing)}.")
        everyone = [normalize_person(row) for row in lines]
    except UnicodeDecodeError:
        raise FileProblem(f"{name} can't be read as text. In Excel, save it as CSV UTF-8.")
    except csv.Error as e:
        raise FileProblem(f"{name} is not a valid CSV file: {e}")
    people = [p for p in everyone if p["id"] and p["name"]["first"] and p["name"]["last"] and (p["phones"] or p["addresses"])]
    rejected = len(everyone) - len(people)
    if not people:
        raise FileProblem(f"No usable records in {name}.")
    if rejected > 0.05 * len(everyone):
        raise FileProblem(f"{rejected} records in {name} have no usable record_id, name, phone or address. Fix the file first.")
    ids = [p["id"] for p in everyone if p["id"]]
    if len(set(ids)) != len(ids):
        raise FileProblem(f"{name} has a repeated record_id.")
    return people


def load_people(path):
    return parse_people(Path(path).read_bytes(), path)


def group_clues(people):
    """Distinct clues in random order: (clue list, owners of each, kind of each)."""
    owners, kinds = defaultdict(list), {}
    for i, p in enumerate(people):
        for clue, kind in make_clues(p["name"], p["phones"], p["addresses"]).items():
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
