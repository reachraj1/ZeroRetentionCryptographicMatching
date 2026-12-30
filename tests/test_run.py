"""Starts the hub on this machine and runs whole matches through it."""
import csv, json, os, secrets, socket, subprocess, sys, threading, time
from pathlib import Path
import pytest
from empmatch import fake, settings, wire
from empmatch.client import Company, Exchange, resolve
from empmatch.people import load_people
from empmatch.rules import unprotected_answer

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.cwd()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    folder = tmp_path_factory.mktemp("poc")
    os.chdir(folder)
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    subprocess.run([sys.executable, "-m", "empmatch", "setup", "local"], env=env, check=True, capture_output=True)
    network = json.loads(Path("network.json").read_text())
    network["hub"]["url"] = f"http://127.0.0.1:{free_port()}"
    Path("network.json").write_text(json.dumps(network))
    hub = subprocess.Popen([sys.executable, "-m", "empmatch", "serve"], env=env,
                           stdout=open("hub.log", "w"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try: wire.requests.get(network["hub"]["url"] + "/health", timeout=1); break
        except wire.requests.RequestException: time.sleep(0.1)
    fake.make("demo", 120, 1500, seed=3)
    yield network
    hub.terminate()
    os.chdir(HOME)


def quiet(text): pass
def company(network, file="demo/employees.csv"): return Company(wire.load_identity("company"), network, file, quiet)
def exchange(network): return Exchange(wire.load_identity("exchange"), network, "demo/users.csv", quiet)


def test_same_answer_as_unprotected(world):
    side = threading.Thread(target=exchange(world).serve, kwargs={"runs": 1}); side.start()
    run_id, flags = company(world).start("results.csv")
    side.join()
    got = {(f["employee_id"], resolve(run_id, f["reference"])): f["level"] for f in flags}
    assert got == unprotected_answer(load_people("demo/employees.csv"), load_people("demo/users.csv"))
    truth = {(r["employee_id"], r["user_id"]) for r in csv.DictReader(open("demo/truth.csv"))}
    assert len(truth & set(got)) >= 0.85 * len(truth)
    left = [f.name for f in Path("data").rglob("*") if f.is_file() and f.name != "run.json"]
    assert left == [], "files were left on the hub"


def test_hub_never_stores_personal_data(world):
    people = load_people("demo/employees.csv") + load_people("demo/users.csv")
    words = {p["id"] for p in people} | {x[2:] for p in people for x in p["phones"]}
    text = "".join(f.read_text(errors="ignore") for f in Path("data").rglob("*") if f.is_file())
    text += Path("hub.log").read_text()
    assert not [w for w in words if w in text]


def test_small_list_is_refused(world):
    lines = Path("demo/employees.csv").read_text().splitlines()
    Path("demo/small.csv").write_text("\n".join(lines[:settings.MIN_ROSTER]))      # header + 99 people
    side = threading.Thread(target=exchange(world).serve, kwargs={"runs": 1}); side.start()
    with pytest.raises(wire.WireError, match="ROSTER_TOO_SMALL"):
        company(world, "demo/small.csv").start()
    side.join()


def test_changed_or_forged_packages_are_refused(world):
    me, run = wire.load_identity("company"), secrets.token_hex(16)
    blob = wire.make_package(me, run, "A1", "exchange", world["exchange"]["box"], 32, bytes(64))
    head, data = wire.open_package(world, blob, run, "A1", "company", "exchange", wire.load_identity("exchange")["box_secret"])
    assert data == bytes(64)
    with pytest.raises(wire.WireError):
        wire.read_header(world, blob[:-1] + bytes([blob[-1] ^ 1]))
    stranger, _ = wire.new_identity("company")
    with pytest.raises(wire.WireError):
        wire.read_header(world, wire.make_package(stranger, run, "A1", "exchange", world["exchange"]["box"], 32, bytes(64)))
    with pytest.raises(wire.WireError):            # the hub cannot open what is meant for the exchange
        wire.open_package(world, blob, run, "A1", "company", "exchange", wire.load_identity("hub")["box_secret"])


def test_strangers_and_wrong_roles_are_turned_away(world):
    stranger, _ = wire.new_identity("company")
    assert wire.Api(stranger, world).call("GET", "/runs").status_code == 401
    seller = wire.Api(wire.load_identity("exchange"), world)
    assert seller.call("POST", "/runs", b"{}").status_code == 403
    assert seller.call("GET", "/runs/../../secrets/hub").status_code in (401, 404)


def test_two_runs_share_nothing():
    from empmatch.curve import new_key
    from empmatch.parallel import scramble_clues
    clues = [b"one", b"two"]
    runs = [set(scramble_clues(secrets.token_bytes(16), new_key(), clues)) for _ in range(2)]
    assert not runs[0] & runs[1]
