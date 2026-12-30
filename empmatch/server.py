"""The hub: runs the mailbox and compares double-locked clues."""
import json, os, shutil, struct, threading, time, traceback
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool as thread
from . import settings as s
from .wire import (WireError, call_text, check_json, fingerprint, load_identity, load_network, make_package,
                   open_package, read_header, rows, _check)

FINAL = ("RESULT_READY", "DONE", "FAILED", "REJECTED")
KEEP_HOURS = 72


class Hub:
    def __init__(self, data_dir):
        self.identity, self.network = load_identity("hub"), load_network()
        self.runs = Path(data_dir) / "runs"
        self.runs.mkdir(parents=True, exist_ok=True)
        self.locks, self.nonces, self.guard = defaultdict(threading.RLock), {}, threading.Lock()
        self.stop = False

    # ---------- storage ----------

    def folder(self, run_id):
        if len(run_id) != 32 or any(c not in "0123456789abcdef" for c in run_id):
            raise HTTPException(404, "UNKNOWN_RUN")
        return self.runs / run_id

    def load(self, run_id):
        try:
            return json.loads((self.folder(run_id) / "run.json").read_text())
        except FileNotFoundError:
            raise HTTPException(404, "UNKNOWN_RUN")

    def save(self, run):
        folder = self.folder(run["request"]["run_id"])
        folder.mkdir(exist_ok=True)
        self.store(folder / "run.json", json.dumps(run).encode())

    def file(self, run_id, kind): return self.folder(run_id) / kind

    def store(self, path, blob):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)

    def open(self, run_id, kind):
        return open_package(self.network, self.file(run_id, kind).read_bytes(), run_id, kind,
                            s.KINDS[kind][0], "hub", self.identity["box_secret"])

    def delete_files(self, run_id, keep=()):
        for f in self.folder(run_id).iterdir():
            if f.name != "run.json" and f.name not in keep:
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
            for path in list(self.runs.glob("*/run.json")):
                run_id = path.parent.name
                try:
                    with self.locks[run_id]:
                        run = self.load(run_id)
                        if run["created"] < time.time() - KEEP_HOURS * 3600:
                            shutil.rmtree(path.parent)
                        elif run["state"] == "ACCEPTED" and all(self.file(run_id, k).exists() for k in ("A2", "B2", "LB")):
                            self.match(run_id, run)
                except Exception as e:          # any problem stops the run and says why
                    code = str(e) if isinstance(e, (WireError, ValueError)) else type(e).__name__
                    if os.environ.get("EMPMATCH_DEBUG"):
                        traceback.print_exc()
                    self.fail(run_id, code)
            time.sleep(0.3)

    def fail(self, run_id, code):
        try:
            run = self.load(run_id)
        except HTTPException:
            return
        self.move(run, "FAILED", error=code)
        self.delete_files(run_id)

    def move(self, run, state, **more):
        run.update(state=state, **more)
        self.save(run)
        print(f"run {run['request']['run_id'][:8]} {state}" + (f": {run['error']}" if run.get("error") else ""), flush=True)

    def match(self, run_id, run):
        """Finds identical values in the two lists. This is all the hub can do with them."""
        _, a2 = self.open(run_id, "A2")
        _, b2 = self.open(run_id, "B2")
        head, lb = self.open(run_id, "LB")
        a2, b2 = rows(a2, 32), rows(b2, 32)
        if (len(a2) != run["request"]["clue_count"] or len(b2) != run["decision"]["clue_count"]
                or len(lb) != 64 * len(b2)):
            raise WireError("COUNT_MISMATCH")
        where = {p: i for i, p in enumerate(a2)}
        if len(where) != len(a2) or len(set(b2)) != len(b2):
            raise WireError("DUPLICATE_POINT")
        out = [struct.pack("<II", where[p], j) + lb[64 * j:64 * j + 64] for j, p in enumerate(b2) if p in where]
        self.store(self.file(run_id, "RS"),
                   make_package(self.identity, run_id, "RS", "company", run["request"]["result_key"], s.KINDS["RS"][2],
                                b"".join(out), {"label_key": head["notes"]["label_key"]}))
        self.delete_files(run_id, keep=("RS",))
        self.move(run, "RESULT_READY", stats={"company_clues": len(a2), "exchange_clues": len(b2),
                                              "matching_clues": len(out)})


def build(data_dir):
    hub = Hub(data_dir)

    @asynccontextmanager
    async def life(app):
        threading.Thread(target=hub.loop, daemon=True).start()
        yield
        hub.stop = True

    app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)

    async def signed(request, *allowed):
        """Checks the signature and that this party may make this call."""
        body = await request.body()
        party = hub.caller(request, body)
        if party not in allowed: raise HTTPException(403, "NOT_ALLOWED")
        return party, body

    def data(body):
        try: return json.loads(body)
        except ValueError: raise HTTPException(422, "BAD_JSON")

    def refuse(e): raise HTTPException(401 if str(e) == "BAD_SIGNATURE" else 422, str(e))

    def view(run, party):
        run_id = run["request"]["run_id"]
        out = {"run_id": run_id, "state": run["state"], "error": run.get("error"),
               "packages": [k for k in s.KINDS if hub.file(run_id, k).exists()]}
        if party == "exchange":                # it must not learn how much matched
            return {**out, "request": run["request"]}
        return {**out, "stats": run.get("stats")}

    def package(kind):
        if kind not in s.KINDS: raise HTTPException(403, "NOT_ALLOWED")
        return s.KINDS[kind]

    @app.get("/health")
    def health():
        return {"ok": True, "fingerprint": fingerprint(hub.network["hub"])}

    @app.post("/runs")
    async def create(request: Request):
        _, body = await signed(request, "company")
        run = data(body)
        try: req = check_json(hub.network["company"], "run", run)
        except WireError as e: refuse(e)
        if hub.folder(req["run_id"]).exists(): raise HTTPException(409, "WRONG_STATE")
        hub.move({"request": run, "created": time.time()}, "REQUESTED")
        return {"ok": True}

    @app.get("/runs")
    async def list_runs(request: Request):
        party, _ = await signed(request, "company", "exchange")
        found = [json.loads(p.read_text()) for p in hub.runs.glob("*/run.json")]
        return [view(r, party) for r in sorted(found, key=lambda r: r["created"])]

    @app.get("/runs/{run_id}")
    async def show(run_id: str, request: Request):
        party, _ = await signed(request, "company", "exchange")
        return view(hub.load(run_id), party)

    @app.post("/runs/{run_id}/decision")
    async def decide(run_id: str, request: Request):
        _, body = await signed(request, "exchange")
        with hub.locks[run_id]:
            run, decision = hub.load(run_id), data(body)
            if run["state"] != "REQUESTED": raise HTTPException(409, "WRONG_STATE")
            try: check = check_json(hub.network["exchange"], "decision", decision)
            except WireError as e: refuse(e)
            if check["run_id"] != run_id: raise HTTPException(422, "BAD_MANIFEST")
            accepted = check["decision"] == "accept"
            hub.move({**run, "decision": decision}, "ACCEPTED" if accepted else "REJECTED", error=check["reason"])
        return {"ok": True}

    @app.put("/runs/{run_id}/{kind}")
    async def upload(run_id: str, kind: str, request: Request):
        party, body = await signed(request, "company", "exchange")
        run = hub.load(run_id)
        sender, reader, size = package(kind)
        if party != sender: raise HTTPException(403, "NOT_ALLOWED")
        if run["state"] != "ACCEPTED": raise HTTPException(409, "WRONG_STATE")
        path = hub.file(run_id, kind)
        if path.exists(): raise HTTPException(409, "LIMIT_REACHED")
        try: header, _ = await thread(read_header, hub.network, body)
        except WireError as e: refuse(e)
        if (header["run_id"], header["kind"], header["sender"], header["reader"], header["row_bytes"]) != \
                (run_id, kind, party, reader, size): raise HTTPException(422, "BAD_MANIFEST")
        await thread(hub.store, path, body)
        return {"ok": True}

    @app.get("/runs/{run_id}/{kind}")
    async def download(run_id: str, kind: str, request: Request):
        party, _ = await signed(request, "company", "exchange")
        hub.load(run_id)                       # 404 if there is no such run
        if party != package(kind)[1]: raise HTTPException(403, "NOT_ALLOWED")
        path = hub.file(run_id, kind)
        if not path.exists(): raise HTTPException(404, "NOT_READY")
        return Response(await thread(path.read_bytes), media_type="application/octet-stream")

    @app.post("/runs/{run_id}/done")
    async def done(run_id: str, request: Request):
        await signed(request, "company")

        def work():
            with hub.locks[run_id]:
                run = hub.load(run_id)
                if run["state"] != "RESULT_READY": raise HTTPException(409, "WRONG_STATE")
                hub.delete_files(run_id)
                hub.move(run, "DONE")
            return {"ok": True}
        return await thread(work)

    @app.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str, request: Request):
        """Either side can stop a run that hasn't finished."""
        party, _ = await signed(request, "company", "exchange")

        def work():
            with hub.locks[run_id]:
                if hub.load(run_id)["state"] in FINAL: raise HTTPException(409, "WRONG_STATE")
                hub.fail(run_id, f"STOPPED_BY_{party.upper()}")
            return {"ok": True}
        return await thread(work)

    return app
