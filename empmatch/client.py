"""The SDK side: what the company and the exchange run on their own machines."""
import csv, json, secrets, struct, time
from collections import defaultdict
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from nacl import bindings as nb
from . import settings as s
from .curve import new_key, padding_point
from .parallel import check_points, scramble_clues, scramble_points
from .people import NICKNAME_HASH, group_clues, new_references, round_up
from .rules import LIKELY, REVIEW, match_evidence, match_level
from .wire import Api, WireError, lock, make_package, open_package, open_sealed, rows, seal_to, sign_json, check_json, unlock

EMPTY = bytes(8)


def now(): return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Party:
    """Shared by both sides."""
    role = pad = None
    run_id = None             # the run this side is working on
    on_send = None            # called with (kind, data) after each file is sent

    def __init__(self, identity, network, people, say=print, state_dir="state"):
        self.identity, self.network, self.say = identity, network, say
        self.hub = Api(identity, network)
        self.people = people
        self.state = Path(state_dir) / self.role
        self.state.mkdir(parents=True, exist_ok=True)

    @cached_property
    def clues(self):
        return group_clues(self.people)

    @property
    def padded_count(self):
        return round_up(len(self.clues[0]), self.pad)

    def scramble_own(self, run, key):
        """This side's clues with one lock on, followed by fakes up to the padded size."""
        clues = self.clues[0]
        return b"".join(scramble_clues(bytes.fromhex(run["run_id"]), key, clues) +
                        [padding_point() for _ in range(self.padded_count - len(clues))])

    def send(self, run, kind, data, reader_box=None, notes=None):
        _, reader, size = s.KINDS[kind]
        box = reader_box or self.network[reader]["box"]
        self.hub.put(run["run_id"], kind,
                     make_package(self.identity, run["run_id"], kind, reader, box, size, data, notes))
        if self.on_send:
            self.on_send(kind, data)

    def wait(self, run, kind, secret=None, minutes=60):
        sender = s.KINDS[kind][0]
        stop = time.time() + minutes * 60
        while time.time() < stop:
            blob = self.hub.get(run["run_id"], kind)
            if blob is not None:
                return open_package(self.network, blob, run["run_id"], kind, sender, self.role,
                                    secret or self.identity["box_secret"])
            self.stop_if_failed(run)
            time.sleep(0.5)
        raise WireError(f"Gave up waiting for {kind}")

    def cancel(self, run_id):
        self.hub.json("POST", f"/runs/{run_id}/cancel")

    def stop_if_failed(self, run):
        info = self.hub.json("GET", f"/runs/{run['run_id']}")
        if info["state"] in ("FAILED", "REJECTED"):
            raise WireError(f"The run stopped: {info.get('error') or info['state']}")


class Company(Party):
    role, pad = "company", s.PAD_COMPANY

    def start(self):
        """Asks for a run and waits for the matches."""
        t0, self.run_id = time.time(), None
        result_public, result_secret = nb.crypto_box_keypair()
        run = sign_json(self.identity, "run", {
            "spec": "poc/1", "run_id": secrets.token_hex(16),
            "purpose": "insider_trading_prevention",
            "attestation": "All records are current employees covered by our trading policy.",
            "roster_count": len(self.people), "clue_count": self.padded_count,
            "norm_version": s.NORM_VERSION, "nickname_sha256": NICKNAME_HASH,
            "result_key": result_public.hex(), "created_at": now()})
        self.hub.json("POST", "/runs", run)
        self.run_id = run["run_id"]
        self.say(f"started run {run['run_id']}")
        while True:
            state = self.hub.json("GET", f"/runs/{run['run_id']}")["state"]
            if state != "REQUESTED":
                break
            time.sleep(0.5)
        self.stop_if_failed(run)
        self.say("the exchange accepted")
        flags = self.match(run, result_secret.hex())
        self.hub.json("POST", f"/runs/{run['run_id']}/done")
        flags.sort(key=lambda f: (f["level"] != LIKELY, f["employee_id"]))
        self.say(f"found {sum(f['level'] == LIKELY for f in flags)} likely and "
                 f"{sum(f['level'] == REVIEW for f in flags)} to review, in {time.time() - t0:.0f} seconds")
        return run["run_id"], flags

    def match(self, run, result_secret):
        raw, key = bytes.fromhex(run["run_id"]), new_key()
        clues, owners, kinds = self.clues
        self.send(run, "A1", self.scramble_own(run, key))
        self.say(f"sent {self.padded_count:,} scrambled clues")
        _, data = self.wait(run, "B1", result_secret)
        theirs = rows(data, 32)
        check_points(theirs)
        self.send(run, "B2", b"".join(scramble_points(key, theirs)))
        del key
        self.say(f"scrambled the exchange's {len(theirs):,} clues again and sent them to the hub")

        header, data = self.wait(run, "RS", result_secret)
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
            level = match_level(found)
            if level:
                flags.append({"employee_id": self.people[person]["id"], "level": level,
                              "evidence": match_evidence(found), "reference": ref.hex()})
        return flags


class Exchange(Party):
    role, pad = "exchange", s.PAD_EXCHANGE

    def policy(self, run):
        """Returns a reason to refuse, or None. The hub cannot switch this off."""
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

    def answer(self, signed, refuse=None):
        """Takes part in a run, or refuses it if a reason is given or the policy has one. Returns True if it took part."""
        run = check_json(self.network["company"], "run", signed)
        self.run_id, reason = run["run_id"], refuse or self.policy(run)
        decision = {"run_id": run["run_id"], "decision": "reject" if reason else "accept", "reason": reason,
                    "clue_count": self.padded_count, "decided_at": now()}
        self.hub.json("POST", f"/runs/{run['run_id']}/decision", sign_json(self.identity, "decision", decision))
        if reason:
            self.say(f"refused run {run['run_id']}: {reason}")
            return False
        self.say(f"accepted run {run['run_id']}")
        refs = self.scramble_and_send(run)
        table = {r.hex(): p["id"] for r, p in zip(refs, self.people)}
        (self.state / f"{run['run_id']}.json").write_text(json.dumps(table))
        self.say("finished. The exchange is not told who matched.")
        return True

    def scramble_and_send(self, run):
        raw = bytes.fromhex(run["run_id"])
        _, data = self.wait(run, "A1")
        theirs = rows(data, 32)
        if len(theirs) != run["clue_count"]:
            raise WireError("COUNT_MISMATCH")
        check_points(theirs)
        _, owners, _ = self.clues
        total, key, label_key = self.padded_count, new_key(), secrets.token_bytes(32)
        refs = new_references(len(self.people))
        labels = [b"".join(refs[o] for o in own).ljust(48, b"\0") for own in owners]
        labels += [bytes(48)] * (total - len(owners))
        self.send(run, "A2", b"".join(scramble_points(key, theirs)))
        self.send(run, "LB", b"".join(lock(label_key, i, raw, x) for i, x in enumerate(labels)),
                  notes={"label_key": seal_to(run["result_key"], label_key)})
        self.send(run, "B1", self.scramble_own(run, key), reader_box=run["result_key"])
        self.say(f"scrambled {total:,} clues and locked the references")
        return refs


def save_results(path, run_id, flags):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, ["run_id", "employee_id", "level", "evidence", "reference", "matched_at"])
        w.writeheader()
        for flag in flags:
            w.writerow({"run_id": run_id, "matched_at": now(), **flag})


def resolve(run_id, reference, state_dir="state"):
    path = Path(state_dir) / "exchange" / f"{run_id}.json"
    if not path.exists():
        raise SystemExit(f"This machine has no record of run {run_id}")
    return json.loads(path.read_text()).get(reference)
