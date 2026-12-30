"""A hub running on this machine, shared by the test files that need one."""
import json, os, socket, subprocess, sys, time
from pathlib import Path
import pytest
from empmatch import fake, wire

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
