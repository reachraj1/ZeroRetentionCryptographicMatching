"""One side's work behind its screen. It lives as long as the server, so reloading the page loses nothing."""
import csv, io, threading, time
from pathlib import Path
import pandas as pd
import requests
from ..client import Company, Exchange, resolve
from ..people import FileProblem, parse_people
from ..rules import EVIDENCE
from ..wire import Api, WireError, check_json, load_identity, load_network

SIDES = {"company": Company, "exchange": Exchange}
OWN_CLUES = {"company": "A1", "exchange": "B1"}      # the file that holds this side's clues with one lock on
MESSAGES = {                                         # code: (what the company reads, what the exchange reads)
    "ROSTER_TOO_SMALL": ("The exchange only answers for lists of 100 people or more.",
                         "Their list has under 100 people, so it could be aimed at one person."),
    "TOO_MANY_CLUES": ("The exchange refused: the list is too big for the number of people on it.",
                       "Their list is too big for the number of people on it."),
    "PURPOSE_NOT_ALLOWED": ("The exchange doesn't answer checks for this purpose.",
                            "You don't answer checks for this purpose."),
    "VERSION_MISMATCH": ("The two sides run different versions of the program.",) * 2,
    "DECLINED": ("The exchange declined the request.", "You declined the request."),
    "STOPPED_BY_COMPANY": ("You withdrew the request.", "The company withdrew the request."),
    "STOPPED_BY_EXCHANGE": ("The check stopped because the exchange had a problem.",
                            "The check stopped because of a problem on this side."),
}


class Desk:
    def __init__(self, role):
        self.role, self.identity, self.network = role, load_identity(role), load_network()
        self.sample = Path("sample.csv") if Path("sample.csv").exists() else None
        self.lock, self.version, self.open = threading.RLock(), 0, True
        self.hub_problem = "Connecting to the hub."
        self.party = self.table = self.file_name = self.list_problem = None
        self.busy, self.requests, self.answered = False, [], []
        self.clear_run()
        threading.Thread(target=self.watch, daemon=True).start()

    def set(self, **values):
        """Changes what the screen shows. A new version number tells the page to redraw."""
        with self.lock:
            if any(getattr(self, k) != v for k, v in values.items()):
                self.__dict__.update(values)
                self.version += 1

    def clear_run(self):
        self.set_run_id(None)
        self.state = self.problem = self.matches = self.stats = None
        self.arrived, self.sent = frozenset(), []

    @property
    def run_id(self): return self.party.run_id if self.party else None

    def set_run_id(self, run_id):
        if self.party: self.party.run_id = run_id

    def explain(self, error):
        for code, texts in MESSAGES.items():
            if code in str(error):
                return texts[self.role == "exchange"]
        return str(error)

    # ---------- the list ----------

    def load(self, name, data):
        if self.busy: return
        with self.lock:
            self.party = self.table = self.file_name = self.list_problem = None
            self.clear_run()
            try:
                self.party = SIDES[self.role](self.identity, self.network, parse_people(data, name), say=lambda text: None)
                self.party.on_send = self.keep_sample
                lines = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
                self.table = pd.DataFrame([{c: row[c] or "" for c in lines.fieldnames} for row in lines])
                self.file_name, self.answered = name, []
            except FileProblem as e:
                self.list_problem = str(e)
            self.version += 1

    def load_sample(self): self.load("The made-up list", self.sample.read_bytes())

    def records(self, ids):
        """This side's own rows, exactly as they were in the file."""
        return self.table.set_index("record_id", drop=False).loc[list(ids)].reset_index(drop=True)

    def keep_sample(self, kind, data):
        """Remembers three of our own clues next to what the other side received for them."""
        if kind != OWN_CLUES[self.role]: return
        _, owners, kinds = self.party.clues
        sent = []
        for want in (1, 4, 3):
            i = next((i for i, k in enumerate(kinds) if k == want), None)
            if i is not None:
                person = self.records([self.party.people[owners[i][0]]["id"]]).iloc[0]
                sent.append({"Person": f"{person['first_name']} {person['last_name']}", "Clue": EVIDENCE[want].capitalize(),
                             "What is sent": data[32 * i:32 * i + 32].hex()})
        self.set(sent=sent)

    # ---------- runs ----------

    def job(self, work):
        """Does the slow part in the background, so the screen keeps working."""
        with self.lock:
            if self.busy: return
            self.clear_run()
            self.busy = True
            self.version += 1

        def run():
            try:
                work()
                self.set(busy=False)
            except Exception as e:
                run_id = self.run_id
                self.set(busy=False, problem=self.problem or self.explain(e))
                if run_id: self.stop(run_id)            # so the other side isn't left waiting
        threading.Thread(target=run, daemon=True).start()

    def stop(self, run_id):
        try: self.party.cancel(run_id)
        except WireError: pass                          # it had already ended

    def ask(self):
        """Company: request a check and wait for the matches."""
        def work():
            _, flags = self.party.start()
            self.set(matches=flags)
        self.job(work)

    def withdraw(self): self.stop(self.run_id)

    def reply(self, request, accept):
        """Exchange: take part in a check, or decline it."""
        def work():
            if self.party.answer(request, None if accept else "DECLINED"):
                self.set(answered=[*self.answered, self.run_id])
        self.job(work)

    def look_up(self, reference):
        """Exchange: the user a reference stands for, or None."""
        for run_id in self.answered:
            user = resolve(run_id, reference.strip().lower())
            if user: return self.records([user])

    # ---------- news from the hub ----------

    def watch(self):
        hub = Api(self.identity, self.network)
        while self.open:
            try: self.look(hub)
            except (WireError, requests.RequestException, ValueError) as e:
                self.set(hub_problem=str(e) if isinstance(e, WireError) else f"No answer from the hub at {hub.url}.")
            time.sleep(0.5)

    def look(self, hub):
        requests.get(hub.url + "/health", timeout=2).raise_for_status()
        runs = hub.json("GET", "/runs", timeout=10)
        news = {"hub_problem": None}
        if self.role == "exchange":
            waiting = []
            for r in runs:
                if r["state"] == "REQUESTED" and r["run_id"] != self.run_id:      # not the one being answered now
                    try: check_json(self.network["company"], "run", r["request"])
                    except WireError: continue          # not signed by the company we know
                    waiting.append(r["request"])
            news["requests"] = waiting
        with self.lock:
            run = next((r for r in runs if r["run_id"] == self.run_id), None)
            if run:
                news.update(state=run["state"], arrived=self.arrived | set(run["packages"]), stats=run.get("stats"))
                if run["state"] in ("FAILED", "REJECTED") and not self.problem:
                    news["problem"] = self.explain(run["error"])
            self.set(**news)
