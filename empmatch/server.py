"""One server program for both machines. The role decides what it does:

  hub       our server: runs the mailbox, compares clues, does half of the scoring
  operator  the second company: adds the matching key, does the other half
"""
import hashlib, hmac, json, os, random, secrets, shutil, socket, struct, threading, time, traceback
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from nacl import bindings as nb
from . import scoring
from . import settings as s
from .curve import new_key
from .parallel import check_points, scramble_points
from .people import round_up
from .wire import (Api, WireError, call_text, check_json, fingerprint, load_identity, load_network, make_package,
                   open_package, read_header, rows, sign_json, _check)

FINAL = ("RESULT_READY", "DONE", "FAILED", "REJECTED")
KEEP_HOURS = 72


class Server:
    def __init__(self, role, data_dir):
        self.role = role
        self.identity, self.network = load_identity(role), load_network()
        self.dir = Path(data_dir) / role
        (self.dir / "runs").mkdir(parents=True, exist_ok=True)
        self.locks, self.nonces, self.guard = defaultdict(threading.RLock), {}, threading.Lock()
        self.keys, self.halves = {}, {}          # matching keys and scoring state live in memory only
        self.asked = {}                          # when the hub last asked the operator about a run
        self.operator = Api(self.identity, self.network, "operator") if role == "hub" else None
        self.stop = False

    # ---------- storage ----------

    def folder(self, run_id):
        if len(run_id) != 32 or any(c not in "0123456789abcdef" for c in run_id):
            raise HTTPException(404, "UNKNOWN_RUN")
        return self.dir / "runs" / run_id

    def load(self, run_id):
        try:
            return json.loads((self.folder(run_id) / "run.json").read_text())
        except FileNotFoundError:
            raise HTTPException(404, "UNKNOWN_RUN")

    def save(self, run):
        folder = self.folder(run["request"]["run_id"])
        folder.mkdir(exist_ok=True)
        tmp = folder / "run.json.tmp"
        tmp.write_text(json.dumps(run))
        tmp.replace(folder / "run.json")

    def file(self, run_id, kind, sender, reader):
        return self.folder(run_id) / f"{kind}.{sender}.{reader}"

    def has(self, run_id, kind, sender, reader): return self.file(run_id, kind, sender, reader).exists()

    def open(self, run_id, kind, sender):
        blob = self.file(run_id, kind, sender, self.role).read_bytes()
        return open_package(self.network, blob, run_id, kind, sender, self.role, self.identity["box_secret"])

    def store(self, path, blob):
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)

    def make(self, run, kind, reader, data, box=None, notes=None):
        size = s.KINDS[run["request"]["option"]][kind][2]
        return make_package(self.identity, run["request"]["run_id"], kind, reader,
                            box or self.network[reader]["box"], size, data, notes)

    def keep(self, run, kind, reader, data, box=None, notes=None):
        self.store(self.file(run["request"]["run_id"], kind, self.role, reader),
                   self.make(run, kind, reader, data, box, notes))

    def delete_files(self, run_id, except_kinds=()):
        for f in self.folder(run_id).iterdir():
            if f.name != "run.json" and f.name.split(".")[0] not in except_kinds:
                f.unlink()

    # ---------- who is calling ----------

    def caller(self, request, body):
        h = request.headers
        party, when, nonce = h.get("x-party", ""), h.get("x-time", "0"), h.get("x-nonce", "")
        try:
            if party not in self.network or abs(time.time() - int(when)) > 300 or len(nonce) != 32:
                raise WireError
            _check(self.network[party]["sign"], call_text(request.method, request.url.path, body, when, nonce),
                   h.get("x-signature", ""))
        except (WireError, ValueError):
            raise HTTPException(401, "BAD_SIGNATURE")
        with self.guard:
            self.nonces = {k: t for k, t in self.nonces.items() if time.time() - t < 900}
            if (party, nonce) in self.nonces:
                raise HTTPException(401, "BAD_SIGNATURE")
            self.nonces[party, nonce] = time.time()
        return party

    # ---------- background work ----------

    def loop(self):
        while not self.stop:
            for path in list((self.dir / "runs").glob("*/run.json")):
                run_id = path.parent.name
                try:
                    with self.locks[run_id]:
                        run = self.load(run_id)
                        if run["created"] < time.time() - KEEP_HOURS * 3600:
                            shutil.rmtree(path.parent)
                            self.forget(run_id)
                            continue
                        if run["state"] in FINAL:
                            continue
                        (self.hub_step if self.role == "hub" else self.operator_step)(run_id, run)
                except Exception as e:          # any problem stops the run and says why
                    code = str(e) if isinstance(e, (WireError, ValueError, scoring.ScoringError)) else type(e).__name__
                    if os.environ.get("EMPMATCH_DEBUG"):
                        traceback.print_exc()
                    self.fail(run_id, code)
            time.sleep(0.3)

    def fail(self, run_id, code):
        try:
            run = self.load(run_id)
        except HTTPException:
            return
        print(f"run {run_id[:8]} FAILED: {code}", flush=True)
        run.update(state="FAILED", error=code)
        self.save(run)
        self.delete_files(run_id)
        self.forget(run_id)
        if self.role == "hub" and run["request"]["option"] == 2:
            try: self.operator.json("POST", f"/runs/{run_id}/done")     # let it clean up too
            except WireError: pass

    def forget(self, run_id):
        self.keys.pop(run_id, None)
        self.asked.pop(run_id, None)
        half = self.halves.pop(run_id, None)
        if half:
            half["half"].clean_up()

    def move(self, run, state, **more):
        run.update(state=state, **more)
        self.save(run)
        print(f"run {run['request']['run_id'][:8]} {state}", flush=True)

    # ---------- the hub ----------

    def hub_step(self, run_id, run):
        if run["state"] == "ACCEPTED":
            if run["request"]["option"] == 2:
                self.operator.json("POST", "/runs", {"request": run["request"], "decision": run["decision"]})
            self.move(run, "COLLECTING")
        elif run["state"] == "COLLECTING":
            if run["request"]["option"] == 1:
                if all(self.has(run_id, k, p, "hub") for k, p in
                       (("A2", "exchange"), ("LB", "exchange"), ("B2", "company"))):
                    self.match_option1(run_id, run)
            elif time.time() - self.asked.get(run_id, 0) > 1:
                self.asked[run_id] = time.time()
                status = self.operator.json("GET", f"/runs/{run_id}")
                if status["state"] == "FAILED":
                    raise WireError(f"second operator: {status['error']}")
                if status["state"] == "LOCKED" and all(self.has(run_id, k, p, "hub") for k in ("TG", "R1")
                                                       for p in ("company", "exchange")):
                    self.score_option2(run_id, run)

    def match_option1(self, run_id, run):
        """Finds identical values in the two lists. This is all the hub can do with them."""
        _, a2 = self.open(run_id, "A2", "exchange")
        _, b2 = self.open(run_id, "B2", "company")
        head, lb = self.open(run_id, "LB", "exchange")
        a2, b2 = rows(a2, 32), rows(b2, 32)
        if (len(a2) != run["request"]["clue_count"] or len(b2) != run["decision"]["clue_count"]
                or len(lb) != 64 * len(b2)):
            raise WireError("COUNT_MISMATCH")
        where = {p: i for i, p in enumerate(a2)}
        if len(where) != len(a2) or len(set(b2)) != len(b2):
            raise WireError("DUPLICATE_POINT")
        out = [struct.pack("<II", where[p], j) + lb[64 * j:64 * j + 64] for j, p in enumerate(b2) if p in where]
        self.keep(run, "RS", "company", b"".join(out), run["request"]["result_key"],
                  {"label_key": head["notes"]["label_key"]})
        self.delete_files(run_id, ("RS",))
        self.move(run, "RESULT_READY", stats={"company_clues": len(a2), "exchange_clues": len(b2),
                                              "matching_clues": len(out)})

    def score_option2(self, run_id, run):
        raw = bytes.fromhex(run_id)
        self.move(run, "FINDING_PAIRS")
        tags = {p: rows(self.open(run_id, "TG", p)[1], 65) for p in ("company", "exchange")}
        for p, want in (("company", run["request"]["clue_count"]), ("exchange", run["decision"]["clue_count"])):
            if len(tags[p]) != want: raise WireError("COUNT_MISMATCH")
            if len({t[:16] for t in tags[p]}) != want: raise WireError("DUPLICATE_CODE")
        where = {t[:16]: i for i, t in enumerate(tags["company"])}
        shared = [(where[t[:16]], j) for j, t in enumerate(tags["exchange"]) if t[:16] in where]

        # ask the second operator for its half of the references, only for clues that matched
        self.operator.put(run_id, "PS", self.make(run, "PS", "operator",
                                                  b"".join(struct.pack("<II", *x) for x in shared)))
        blob = self.wait_operator(run_id, "PR")
        _, data = open_package(self.network, blob, run_id, "PR", "operator", "hub", self.identity["box_secret"])
        replies = rows(data, 96)
        if len(replies) != len(shared): raise WireError("COUNT_MISMATCH")
        join = lambda a, b: [r for r in rows(bytes(x ^ y for x, y in zip(a, b)), 8) if any(r)]
        weight = defaultdict(int)
        for (i, j), reply in zip(shared, replies):
            for e in join(tags["company"][i][17:], reply[:48]):
                for u in join(tags["exchange"][j][17:], reply[48:]):
                    weight[e, u] += tags["company"][i][16]
        by_person = defaultdict(list)
        for (e, u), w in weight.items():
            by_person[e].append((w, secrets.token_bytes(4), u))
        pairs = [e + u for e, found in by_person.items()
                 for _, _, u in sorted(found, reverse=True)[:s.MAX_PAIRS_PER_EMPLOYEE]]
        random.SystemRandom().shuffle(pairs)
        real = len(pairs)
        size = scoring.batch_size(max(real, 1))
        pairs += [scoring.FILLER] * (round_up(max(real, 1), size) - real)
        self.operator.put(run_id, "PL", self.make(run, "PL", "operator", b"".join(pairs)))

        # score together
        self.move(run, "SCORING")
        half = scoring.Half(self.dir / "scoring" / run_id, 0, self.addresses())
        self.halves[run_id] = {"half": half}
        pieces = {p: {r[:8]: r[8:] for r in rows(self.open(run_id, "R1", p)[1], 100)} for p in ("company", "exchange")}
        asked = sign_json(self.identity, "score", {"run_id": run_id, "certificate": half.certificate()})
        reply = {}
        def ask(): reply.update(self.operator.json("POST", f"/runs/{run_id}/score", asked, timeout=1800))
        t = threading.Thread(target=ask); t.start()
        hashes = half.prepare(pairs, pieces["company"], pieces["exchange"])
        t.join()
        if not reply: raise WireError("SCORING_FAILED: no answer from the second operator")
        body = check_json(self.network["operator"], "score", reply)
        if body["run_id"] != run_id or body["hashes"] != hashes:
            raise WireError("SCORING_FAILED: the two servers have different programs")
        half.trust(body["certificate"])
        began = time.time()
        halves = half.score()
        self.keep(run, "AN1", "company", half.answers(halves, pairs, self.pad_key(raw, "operator")),
                  run["request"]["result_key"])
        self.wait_operator_state(run_id, "SCORED")
        self.forget(run_id)
        self.delete_files(run_id, ("AN1",))
        self.move(run, "RESULT_READY", stats={
            "company_clues": len(tags["company"]), "exchange_clues": len(tags["exchange"]),
            "matching_clues": len(shared), "pairs_scored": real, "scoring_seconds": round(time.time() - began, 1)})

    def wait_operator(self, run_id, kind, seconds=1800):
        stop = time.time() + seconds
        while time.time() < stop:
            blob = self.operator.get(run_id, kind)
            if blob is not None: return blob
            self.wait_operator_state(run_id, None)
            time.sleep(0.3)
        raise WireError(f"Gave up waiting for {kind}")

    def wait_operator_state(self, run_id, state, seconds=600):
        stop = time.time() + seconds
        while time.time() < stop:
            now = self.operator.json("GET", f"/runs/{run_id}")
            if now["state"] == "FAILED": raise WireError(f"second operator: {now['error']}")
            if state is None or now["state"] == state: return
            time.sleep(0.3)
        raise WireError("SCORING_FAILED: the second operator did not finish")

    # ---------- the second operator ----------

    def operator_step(self, run_id, run):
        if run["state"] == "OPEN":
            for side, want in (("company", run["request"]["clue_count"]), ("exchange", run["decision"]["clue_count"])):
                if self.has(run_id, "Q", side, "operator") and not self.has(run_id, "QR", "operator", side):
                    points = rows(self.open(run_id, "Q", side)[1], 32)
                    if len(points) != want: raise WireError("COUNT_MISMATCH")
                    if run_id not in self.keys: raise WireError("KEY_LOST: the server restarted, start a new run")
                    check_points(points)
                    self.keep(run, "QR", side, b"".join(scramble_points(self.keys[run_id], points)))
            if all(self.has(run_id, k, p, "operator") for k in ("OP", "R2") for p in ("company", "exchange")):
                self.keys.pop(run_id, None)       # the matching key is gone from here on
                self.move(run, "LOCKED")
        elif run["state"] == "LOCKED":
            if self.has(run_id, "PS", "hub", "operator") and not self.has(run_id, "PR", "operator", "hub"):
                asked = [struct.unpack("<II", r) for r in rows(self.open(run_id, "PS", "hub")[1], 8)]
                own = {p: rows(self.open(run_id, "OP", p)[1], 48) for p in ("company", "exchange")}
                for side, column in (("company", 0), ("exchange", 1)):
                    places = [x[column] for x in asked]
                    if len(set(places)) != len(places) or any(i >= len(own[side]) for i in places):
                        raise WireError("LIMIT_REACHED: the hub asked for too much")
                self.keep(run, "PR", "hub", b"".join(own["company"][i] + own["exchange"][j] for i, j in asked))

    def register(self, run):
        """The second operator checks both signatures itself instead of trusting the hub."""
        request = check_json(self.network["company"], "run", run["request"])
        decision = check_json(self.network["exchange"], "decision", run["decision"])
        if request["run_id"] != decision["run_id"] or decision["decision"] != "accept" or request["option"] != 2:
            raise WireError("NOT_ALLOWED")
        if request["clue_count"] > request["roster_count"] * s.MAX_CLUES_PER_PERSON + s.PAD_COMPANY:
            raise WireError("TOO_MANY_CLUES")
        self.keys[request["run_id"]] = new_key()
        self.move({"request": run["request"], "decision": run["decision"], "created": time.time()}, "OPEN")

    def start_scoring(self, run_id, run, body):
        pairs = rows(self.open(run_id, "PL", "hub")[1], 16)
        pieces = {p: {r[:8]: r[8:] for r in rows(self.open(run_id, "R2", p)[1], 100)} for p in ("company", "exchange")}
        count = defaultdict(int)
        for p in pairs:
            if p != scoring.FILLER:
                if p[:8] not in pieces["company"] or p[8:] not in pieces["exchange"]:
                    raise WireError("UNKNOWN_REFERENCE")
                count[p[:8]] += 1
        if max(count.values(), default=0) > s.MAX_PAIRS_PER_EMPLOYEE:
            raise WireError("LIMIT_REACHED: too many pairs for one person")
        half = scoring.Half(self.dir / "scoring" / run_id, 1, self.addresses())
        self.halves[run_id] = {"half": half}
        certificate = half.certificate()
        half.trust(body["certificate"])
        hashes = half.prepare(pairs, pieces["company"], pieces["exchange"])
        self.move(run, "SCORING")

        def work():
            try:
                halves = half.score()
                self.keep(run, "AN2", "company", half.answers(halves, pairs, self.pad_key(bytes.fromhex(run_id), "hub")),
                          run["request"]["result_key"])
                self.forget(run_id)
                self.delete_files(run_id, ("AN2",))
                self.move(run, "SCORED")
            except Exception as e:
                self.fail(run_id, f"SCORING_FAILED: {e}")
        threading.Thread(target=work, daemon=True).start()
        return sign_json(self.identity, "score", {"run_id": run_id, "certificate": certificate, "hashes": hashes})

    # ---------- shared ----------

    def addresses(self):
        return [self.network["hub"]["scoring"], self.network["operator"]["scoring"]]

    def pad_key(self, run_id, other):
        """Both servers work out the same key; the company and the exchange cannot."""
        shared = nb.crypto_scalarmult(bytes.fromhex(self.identity["box_secret"]), bytes.fromhex(self.network[other]["box"]))
        prk = hmac.new(run_id, shared, hashlib.sha256).digest()
        return hmac.new(prk, b"empmatch/answer-pad/v1\x01", hashlib.sha256).digest()

    def listen_briefly(self, seconds=15):
        """Opens this server's scoring port for a moment so the other server can test it."""
        port = int(self.network[self.role]["scoring"].rsplit(":", 1)[1])
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try: sock.bind(("0.0.0.0", port))
        except OSError: return sock.close()       # already open, from a check a moment ago or a run
        sock.listen(1); sock.settimeout(seconds)
        def wait():
            try: sock.accept()[0].close()
            except OSError: pass
            finally: sock.close()
        threading.Thread(target=wait, daemon=True).start()

    def check_link(self):
        """Hub only: can each server reach the other's scoring port?"""
        self.listen_briefly()
        answer = self.operator.json("POST", "/check", timeout=60)
        host, port = self.network["operator"]["scoring"].rsplit(":", 1)
        return {**answer, "hub_reaches_operator": scoring.can_connect(host, int(port))}


def build(role, data_dir):
    me = Server(role, data_dir)

    @asynccontextmanager
    async def life(app):
        threading.Thread(target=me.loop, daemon=True).start()
        yield
        me.stop = True

    app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health():
        return {"ok": True, "role": role, "fingerprint": fingerprint(me.network[role]), "scoring": scoring.installed()}

    async def signed(request: Request):
        body = await request.body()
        return me.caller(request, body), body

    def data(body):
        try: return json.loads(body)
        except ValueError: raise HTTPException(422, "BAD_JSON")

    def refuse(e): raise HTTPException(401 if str(e) == "BAD_SIGNATURE" else 422, str(e))

    def view(run, party):
        out = {"run_id": run["request"]["run_id"], "state": run["state"], "error": run.get("error"),
               "stats": run.get("stats")}
        return {**out, "request": run["request"]} if party == "exchange" else out

    from starlette.concurrency import run_in_threadpool as thread

    @app.post("/runs")
    async def create(request: Request):
        party, body = await signed(request)
        run = data(body)
        if role == "hub":
            if party != "company": raise HTTPException(403, "NOT_ALLOWED")
            try: req = check_json(me.network["company"], "run", run)
            except WireError as e: refuse(e)
            if me.folder(req["run_id"]).exists(): raise HTTPException(409, "WRONG_STATE")
            if req["option"] not in s.KINDS: raise HTTPException(422, "UNKNOWN_OPTION")
            if req["option"] == 2:
                if not scoring.installed(): raise HTTPException(409, "SCORING_NOT_INSTALLED")
                if not me.halves:                # say so now instead of getting stuck later
                    try: link = await thread(me.check_link)
                    except WireError as e: refuse(e)
                    if not all(link.values()): raise HTTPException(409, "SCORING_PORT_BLOCKED: run ping to see which one")
            me.move({"request": run, "created": time.time()}, "REQUESTED")
        else:
            if party != "hub": raise HTTPException(403, "NOT_ALLOWED")
            if not scoring.installed(): raise HTTPException(409, "SCORING_NOT_INSTALLED")
            if me.folder(run["request"]["run_id"]).exists(): return {"ok": True}
            try: me.register(run)
            except WireError as e: refuse(e)
        return {"ok": True}

    @app.get("/runs")
    async def list_runs(request: Request):
        party, _ = await signed(request)
        if role != "hub" or party not in ("company", "exchange"): raise HTTPException(403, "NOT_ALLOWED")
        found = [json.loads(p.read_text()) for p in (me.dir / "runs").glob("*/run.json")]
        return [view(r, party) for r in sorted(found, key=lambda r: r["created"])]

    @app.get("/runs/{run_id}")
    async def show(run_id: str, request: Request):
        party, _ = await signed(request)
        return view(me.load(run_id), party)

    @app.post("/runs/{run_id}/decision")
    async def decide(run_id: str, request: Request):
        party, body = await signed(request)
        if role != "hub" or party != "exchange": raise HTTPException(403, "NOT_ALLOWED")
        with me.locks[run_id]:
            run, decision = me.load(run_id), data(body)
            if run["state"] != "REQUESTED": raise HTTPException(409, "WRONG_STATE")
            try: check = check_json(me.network["exchange"], "decision", decision)
            except WireError as e: refuse(e)
            if check["run_id"] != run_id: raise HTTPException(422, "BAD_MANIFEST")
            accepted = check["decision"] == "accept"
            me.move({**run, "decision": decision}, "ACCEPTED" if accepted else "REJECTED", error=check["reason"])
        return {"ok": True}

    def allowed(run, kind, place=role):
        kinds = s.KINDS[run["request"]["option"]]
        if kind not in kinds or kinds[kind][3] != place: raise HTTPException(403, "NOT_ALLOWED")
        return kinds[kind]

    @app.put("/runs/{run_id}/{kind}")
    async def upload(run_id: str, kind: str, request: Request):
        party, body = await signed(request)
        run = me.load(run_id)
        senders, reader, size, _ = allowed(run, kind)
        if party not in senders: raise HTTPException(403, "NOT_ALLOWED")
        if run["state"] in FINAL or run["state"] == "REQUESTED": raise HTTPException(409, "WRONG_STATE")
        path = me.file(run_id, kind, party, reader)
        if path.exists(): raise HTTPException(409, "LIMIT_REACHED")
        try: header, _ = await thread(read_header, me.network, body)
        except WireError as e: refuse(e)
        if (header["run_id"], header["kind"], header["sender"], header["reader"], header["row_bytes"]) != \
                (run_id, kind, party, reader, size): raise HTTPException(422, "BAD_MANIFEST")
        await thread(me.store, path, body)
        return {"ok": True}

    @app.get("/runs/{run_id}/{kind}")
    async def download(run_id: str, kind: str, request: Request):
        party, _ = await signed(request)
        senders, reader, _, _ = allowed(me.load(run_id), kind)
        if party != reader and not (reader == "side" and party in ("company", "exchange")):
            raise HTTPException(403, "NOT_ALLOWED")
        for sender in senders:
            path = me.file(run_id, kind, sender, party)
            if path.exists(): return Response(await thread(path.read_bytes), media_type="application/octet-stream")
        raise HTTPException(404, "NOT_READY")

    @app.post("/runs/{run_id}/score")
    async def score(run_id: str, request: Request):
        party, body = await signed(request)
        if role != "operator" or party != "hub": raise HTTPException(403, "NOT_ALLOWED")

        def work():
            with me.locks[run_id]:
                run = me.load(run_id)
                if run["state"] != "LOCKED" or not me.has(run_id, "PL", "hub", "operator"):
                    raise HTTPException(409, "WRONG_STATE")
                try:
                    return me.start_scoring(run_id, run, check_json(me.network["hub"], "score", data(body)))
                except (WireError, scoring.ScoringError) as e:
                    me.fail(run_id, str(e))
                    refuse(e)
        return await thread(work)

    @app.post("/runs/{run_id}/done")
    async def done(run_id: str, request: Request):
        party, _ = await signed(request)
        if party != ("company" if role == "hub" else "hub"): raise HTTPException(403, "NOT_ALLOWED")

        def work():
            with me.locks[run_id]:
                run = me.load(run_id)
                if role == "hub" and run["state"] != "RESULT_READY": raise HTTPException(409, "WRONG_STATE")
                me.delete_files(run_id)
                me.forget(run_id)
                if run["state"] != "FAILED": me.move(run, "DONE")
                if role == "hub" and run["request"]["option"] == 2:
                    me.operator.json("POST", f"/runs/{run_id}/done")
            return {"ok": True}
        return await thread(work)

    @app.post("/check")
    async def check(request: Request):
        """Tests the link between the two servers in both directions."""
        party, body = await signed(request)

        def work():
            if role == "operator":
                if party != "hub": raise HTTPException(403, "NOT_ALLOWED")
                me.listen_briefly()
                host, port = me.network["hub"]["scoring"].rsplit(":", 1)
                return {"operator_reaches_hub": scoring.can_connect(host, int(port))}
            try: return me.check_link()
            except WireError as e: refuse(e)
        return await thread(work)

    return app
