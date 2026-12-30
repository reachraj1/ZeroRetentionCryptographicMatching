"""Runs one half of the joint scoring program (MP-SPDZ)."""
import os, re, secrets, shutil, socket, subprocess, sys
from pathlib import Path
from . import settings as s
from .pairs_io import answer_row, difference, write_batch

ROOT = Path(__file__).resolve().parent.parent
MPC = Path(os.environ.get("MPSPDZ", ROOT / "mp-spdz")).resolve()
PROGRAM = ROOT / "scoring" / "empmatch_score.mpc"
FILLER = bytes(16)


class ScoringError(Exception):
    pass


def installed():
    return (MPC / "semi-bin-party.x").exists()


def batch_size(pair_count):
    return 1024 if pair_count <= 8 * 1024 else 8192


def can_connect(host, port, seconds=5):
    try:
        socket.create_connection((host, port), timeout=seconds).close()
        return True
    except OSError:
        return False


class Half:
    """party 0 = hub, party 1 = second operator."""

    def __init__(self, folder, party, addresses):
        self.party, self.dir = party, Path(folder)
        if self.dir.exists():
            shutil.rmtree(self.dir)
        (self.dir / "Player-Data").mkdir(parents=True)
        (self.dir / "Programs" / "Source").mkdir(parents=True)
        shutil.copy(PROGRAM, self.dir / "Programs" / "Source")
        (self.dir / "hosts.txt").write_text("\n".join(addresses) + "\n")
        self.hidden, self.jobs = [], []

    def _run(self, *cmd):
        r = subprocess.run([str(c) for c in cmd], cwd=self.dir, capture_output=True, text=True)
        if r.returncode:
            raise ScoringError(f"{Path(str(cmd[0])).name} failed: {(r.stderr or r.stdout)[-400:]}")
        return r.stdout + r.stderr

    def certificate(self):
        """A new certificate for this run only. The private key never leaves this machine."""
        me = f"Player-Data/P{self.party}"
        self._run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "2",
                  "-out", f"{me}.pem", "-keyout", f"{me}.key", "-subj", f"/CN=P{self.party}")
        return (self.dir / f"{me}.pem").read_text()

    def trust(self, certificate):
        (self.dir / f"Player-Data/P{1 - self.party}.pem").write_text(certificate)
        self._run("openssl", "rehash", "Player-Data")

    def prepare(self, pairs, company_pieces, exchange_pieces):
        """Writes this server's inputs and compiles the program. Returns the program hashes."""
        size = batch_size(len(pairs))
        batches = len(pairs) // size
        hashes = []
        for job, start in enumerate(range(0, batches, s.BATCHES_PER_JOB)):
            count = min(s.BATCHES_PER_JOB, batches - start)
            with open(self.dir / f"Player-Data/Job{job}-P{self.party}-0", "w") as f:
                for b in range(start, start + count):
                    diffs = [secrets.randbits(1200) if p == FILLER else
                             difference(company_pieces[p[:8]], exchange_pieces[p[8:]])
                             for p in pairs[b * size:(b + 1) * size]]
                    hide = secrets.randbits(size), secrets.randbits(size)
                    self.hidden.append(hide)
                    write_batch(f, diffs, *hide)
            name = f"empmatch_score-{size}-{count}"
            if name not in [n for n, _ in self.jobs]:
                text = self._run(sys.executable, MPC / "compile.py", "-B", "32", "empmatch_score", size, count)
                found = re.search(r"Hash: (\w+)", text)
                if not found:
                    raise ScoringError("the compiler did not print a program hash")
                hashes.append(found[1])
            self.jobs.append((name, count))
        self.size = size
        return hashes

    def score(self, seconds=3600):
        """Runs every job with the other server. Returns this server's halves: [(flagged, likely)] per batch."""
        printed = []
        for job, (name, count) in enumerate(self.jobs):
            cmd = [str(MPC / "semi-bin-party.x"), "-p", str(self.party), "-N", "2", "-ip", "hosts.txt",
                   "-IF", f"Player-Data/Job{job}", name]
            try:
                r = subprocess.run(cmd, cwd=self.dir, capture_output=True, text=True, timeout=seconds)
            except subprocess.TimeoutExpired:
                raise ScoringError("the two servers could not finish scoring in time")
            if r.returncode:
                raise ScoringError(f"scoring stopped: {(r.stderr or r.stdout)[-400:]}")
            if self.party == 0:
                lines = [l.split() for l in r.stdout.splitlines() if re.fullmatch(r"-?\d+ -?\d+", l.strip())]
                if len(lines) != count:
                    raise ScoringError("scoring gave the wrong number of answers")
                printed += [tuple(int(v) % (1 << self.size) for v in l) for l in lines]
        if self.party == 1:
            return self.hidden
        return [(p[0] ^ h[0], p[1] ^ h[1]) for p, h in zip(printed, self.hidden)]

    def answers(self, halves, pairs, pad_key):
        out = []
        for i, p in enumerate(pairs):
            batch, bit = divmod(i, self.size)
            flagged, likely = (halves[batch][q] >> bit & 1 for q in (0, 1))
            out.append(answer_row(pad_key, i, flagged, likely, p[:8], p[8:]))
        return b"".join(out)

    def clean_up(self):
        shutil.rmtree(self.dir, ignore_errors=True)
