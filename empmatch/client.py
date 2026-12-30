"""The SDK side: what the company and the exchange run on their own machines."""
import csv, json, secrets, struct, time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from nacl import bindings as nb
from . import settings as s
from .curve import new_key, padding_point
from .parallel import check_points, finish_codes, scramble_clues, scramble_points
from .people import NICKNAME_HASH, group_clues, load_people, new_references, round_up, shuffle
from .record import build_record, split
from .rules import LIKELY, REVIEW, option1_evidence, option1_level
from .wire import Api, WireError, lock, make_package, open_package, open_sealed, rows, seal_to, sign_json, check_json, unlock

EMPTY = bytes(8)


def now(): return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Party:
    """Shared by both sides."""
    role = None

    def __init__(self, identity, network, data_file, say=print, state_dir="state"):
        self.identity, self.network, self.say = identity, network, say
        self.hub, self.operator = Api(identity, network, "hub"), None
        self.people = load_people(data_file)
        self.state = Path(state_dir) / self.role
        self.state.mkdir(parents=True, exist_ok=True)
        self.prepared = {}

    def server(self, name):
        if name == "operator":
            self.operator = self.operator or Api(self.identity, self.network, "operator")
            return self.operator
        return self.hub

    def clues_for(self, option):
        if option not in self.prepared:
            self.prepared[option] = group_clues(self.people, option)
        return self.prepared[option]

    def padded_count(self, option):
        step = s.PAD_COMPANY if self.role == "company" else s.PAD_EXCHANGE
        return round_up(len(self.clues_for(option)[0]), step)

    def send(self, run, kind, data, reader_box=None, notes=None):
        _, reader, size, place = s.KINDS[run["option"]][kind]
        box = reader_box or self.network[reader]["box"]
        self.server(place).put(run["run_id"], kind,
                               make_package(self.identity, run["run_id"], kind, reader, box, size, data, notes))

    def wait(self, run, kind, sender, secret=None, minutes=60):
        place = s.KINDS[run["option"]][kind][3]
        stop = time.time() + minutes * 60
        while time.time() < stop:
            blob = self.server(place).get(run["run_id"], kind)
            if blob is not None:
                return open_package(self.network, blob, run["run_id"], kind, sender, self.role,
                                    secret or self.identity["box_secret"])
            self.stop_if_failed(run)
            time.sleep(0.5)
        raise WireError(f"Gave up waiting for {kind}")

    def stop_if_failed(self, run):
        info = self.hub.json("GET", f"/runs/{run['run_id']}")
        if info["state"] in ("FAILED", "REJECTED"):
            raise WireError(f"The run stopped: {info.get('error') or info['state']}")

    # ---- Option 2 work that both sides do the same way ----

    def split_and_send(self, run):
        run_id, raw = run["run_id"], bytes.fromhex(run["run_id"])
        clues, owners, kinds = self.clues_for(2)
        total = self.padded_count(2)
        refs = new_references(len(self.people))

        key = new_key()
        points = scramble_clues(raw, key, clues) + [padding_point() for _ in range(total - len(clues))]
        self.send(run, "Q", b"".join(points))
        self.say(f"sent {total:,} scrambled clues to the second operator")
        _, data = self.wait(run, "QR", "operator")
        back = rows(data, 32)
        if len(back) != total:
            raise WireError("COUNT_MISMATCH")
        check_points(back)
        codes = finish_codes(raw, key, back[:len(clues)])
        del key

        order = list(range(total))
        shuffle(order)
        for_hub, for_operator = [], []
        for i in order:
            if i < len(clues):
                one, two = split(b"".join(refs[o] for o in owners[i]).ljust(48, b"\0"), 48)
                for_hub.append(codes[i] + bytes([1 if kinds[i] >= 32 else 10]) + one)
                for_operator.append(two)
            else:                              # padding, never matches anything
                for_hub.append(secrets.token_bytes(16) + b"\x01" + secrets.token_bytes(48))
                for_operator.append(secrets.token_bytes(48))

        step = s.PAD_COMPANY if self.role == "company" else s.PAD_EXCHANGE
        pieces = []
        for ref, p in zip(refs, self.people):
            one, two = split(build_record(p["name"], p["phones"], p["addresses"]), 92)
            pieces.append((ref + one, ref + two))
        for _ in range(round_up(len(pieces), step) - len(pieces)):
            ref = secrets.token_bytes(8)
            pieces.append((ref + secrets.token_bytes(92), ref + secrets.token_bytes(92)))
        shuffle(pieces)

        self.send(run, "TG", b"".join(for_hub))
        self.send(run, "OP", b"".join(for_operator))
        self.send(run, "R1", b"".join(a for a, _ in pieces))
        self.send(run, "R2", b"".join(b for _, b in pieces))
        self.say(f"split {len(self.people):,} records in two and sent one half to each server")
        return refs


class Company(Party):
    role = "company"

    def start(self, option, results_file="results.csv"):
        t0 = time.time()
        result_public, result_secret = nb.crypto_box_keypair()
        run = sign_json(self.identity, "run", {
            "spec": f"poc-option{option}/1", "option": option, "run_id": secrets.token_hex(16),
            "purpose": "insider_trading_prevention",
            "attestation": "All records are current employees covered by our trading policy.",
            "roster_count": len(self.people), "clue_count": self.padded_count(option),
            "norm_version": s.NORM_VERSION, "nickname_sha256": NICKNAME_HASH,
            "result_key": result_public.hex(), "created_at": now()})
        self.hub.json("POST", "/runs", run)
        self.say(f"started run {run['run_id']} (option {option})")
        while True:
            state = self.hub.json("GET", f"/runs/{run['run_id']}")["state"]
            if state != "REQUESTED":
                break
            time.sleep(0.5)
        self.stop_if_failed(run)
        self.say("the exchange accepted")
        flags = (self.option1 if option == 1 else self.option2)(run, result_secret.hex())
        self.hub.json("POST", f"/runs/{run['run_id']}/done")
        flags.sort(key=lambda f: (f["level"] != LIKELY, f["employee_id"]))
        with open(results_file, "w", newline="") as f:
            w = csv.DictWriter(f, ["run_id", "employee_id", "level", "evidence", "reference", "matched_at"])
            w.writeheader()
            for flag in flags:
                w.writerow({"run_id": run["run_id"], "matched_at": now(), **flag})
        self.say(f"found {sum(f['level'] == LIKELY for f in flags)} likely and "
                 f"{sum(f['level'] == REVIEW for f in flags)} to review, in {time.time() - t0:.0f} seconds")
        return run["run_id"], flags

    def option1(self, run, result_secret):
        raw = bytes.fromhex(run["run_id"])
        clues, owners, kinds = self.clues_for(1)
        total, key = run["clue_count"], new_key()
        self.send(run, "A1", b"".join(scramble_clues(raw, key, clues) +
                                      [padding_point() for _ in range(total - len(clues))]))
        self.say(f"sent {total:,} scrambled clues")
        _, data = self.wait(run, "B1", "exchange", result_secret)
        theirs = rows(data, 32)
        check_points(theirs)
        self.send(run, "B2", b"".join(scramble_points(key, theirs)))
        del key
        self.say(f"scrambled the exchange's {len(theirs):,} clues again and sent them to the hub")

        header, data = self.wait(run, "RS", "hub", result_secret)
        flags, seen = [], defaultdict(set)
        if data:
            label_key = open_sealed(result_secret, header["notes"]["label_key"])
            for row in rows(data, 72):
                mine, other = struct.unpack("<II", row[:8])
                refs = unlock(label_key, other, raw, row[8:])
                if mine < len(clues):
                    for ref in rows(refs, 8):
                        if ref != EMPTY:
                            for person in owners[mine]:
                                seen[person, ref].add(kinds[mine])
        for (person, ref), found in seen.items():
            level = option1_level(found)
            if level:
                flags.append({"employee_id": self.people[person]["id"], "level": level,
                              "evidence": option1_evidence(found), "reference": ref.hex()})
        return flags

    def option2(self, run, result_secret):
        refs = self.split_and_send(run)
        self.say("waiting for the two servers to score the pairs together")
        _, one = self.wait(run, "AN1", "hub", result_secret)
        _, two = self.wait(run, "AN2", "operator", result_secret)
        if len(one) != len(two):
            raise WireError("ANSWER_CORRUPT")
        mine, flags = {r: i for i, r in enumerate(refs)}, []
        for a, b in zip(rows(one, 17), rows(two, 17)):
            row = bytes(x ^ y for x, y in zip(a, b))
            if row[0] & 1:
                if row[1:9] not in mine or row[0] > 3:
                    raise WireError("ANSWER_CORRUPT")
                flags.append({"employee_id": self.people[mine[row[1:9]]]["id"],
                              "level": LIKELY if row[0] & 2 else REVIEW, "evidence": "", "reference": row[9:].hex()})
            elif any(row):
                raise WireError("ANSWER_CORRUPT")
        return flags


class Exchange(Party):
    role = "exchange"

    def policy(self, run):
        """Returns a reason to refuse, or None. The servers cannot switch this off."""
        if run["purpose"] not in s.PURPOSES: return "PURPOSE_NOT_ALLOWED"
        if run["norm_version"] != s.NORM_VERSION or run["nickname_sha256"] != NICKNAME_HASH: return "VERSION_MISMATCH"
        if run["roster_count"] < s.MIN_ROSTER: return "ROSTER_TOO_SMALL"
        if run["clue_count"] > run["roster_count"] * s.MAX_CLUES_PER_PERSON + s.PAD_COMPANY: return "TOO_MANY_CLUES"
        return None

    def serve(self, runs=None):
        """Answers runs until stopped, or until it has answered `runs` of them."""
        done = 0
        self.say(f"ready with {len(self.people):,} users, waiting for runs")
        while runs is None or done < runs:
            for info in self.hub.json("GET", "/runs"):
                if info["state"] == "REQUESTED":
                    try:
                        self.answer(info["request"])
                    except WireError as e:
                        self.say(f"run failed: {e}")
                    done += 1
            time.sleep(0.5)

    def answer(self, signed):
        run = check_json(self.network["company"], "run", signed)
        reason = self.policy(run)
        decision = {"run_id": run["run_id"], "decision": "reject" if reason else "accept", "reason": reason,
                    "clue_count": self.padded_count(run["option"]), "decided_at": now()}
        self.hub.json("POST", f"/runs/{run['run_id']}/decision", sign_json(self.identity, "decision", decision))
        if reason:
            return self.say(f"refused run {run['run_id']}: {reason}")
        self.say(f"accepted run {run['run_id']} (option {run['option']})")
        refs = (self.option1 if run["option"] == 1 else self.split_and_send)(run)
        table = {r.hex(): p["id"] for r, p in zip(refs, self.people)}
        (self.state / f"{run['run_id']}.json").write_text(json.dumps(table))
        self.say("finished. The exchange is not told who matched.")

    def option1(self, run):
        raw = bytes.fromhex(run["run_id"])
        _, data = self.wait(run, "A1", "company")
        theirs = rows(data, 32)
        if len(theirs) != run["clue_count"]:
            raise WireError("COUNT_MISMATCH")
        check_points(theirs)
        clues, owners, _ = self.clues_for(1)
        total, key, label_key = self.padded_count(1), new_key(), secrets.token_bytes(32)
        refs = new_references(len(self.people))
        labels = [b"".join(refs[o] for o in own).ljust(48, b"\0") for own in owners]
        labels += [bytes(48)] * (total - len(clues))
        self.send(run, "A2", b"".join(scramble_points(key, theirs)))
        self.send(run, "LB", b"".join(lock(label_key, i, raw, x) for i, x in enumerate(labels)),
                  notes={"label_key": seal_to(run["result_key"], label_key)})
        self.send(run, "B1", b"".join(scramble_clues(raw, key, clues) +
                                      [padding_point() for _ in range(total - len(clues))]),
                  reader_box=run["result_key"])
        self.say(f"scrambled {total:,} clues and locked the references")
        return refs


def resolve(run_id, reference, state_dir="state"):
    path = Path(state_dir) / "exchange" / f"{run_id}.json"
    if not path.exists():
        raise SystemExit(f"This machine has no record of run {run_id}")
    return json.loads(path.read_text()).get(reference)
