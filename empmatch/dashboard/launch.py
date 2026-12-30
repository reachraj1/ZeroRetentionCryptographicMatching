"""Starts the dashboards. Each one is its own server, with its own list and its own key."""
import json, os, shutil, socket, subprocess, sys, tempfile, time, webbrowser
from pathlib import Path
import requests
from ..wire import new_network

ROOT = Path(__file__).resolve().parents[2]
APP = Path(__file__).with_name("app.py")
PORTS = {"hub": 8000, "company": 8501, "exchange": 8502}
COLORS = {"company": "#1d4ed8", "exchange": "#7c3aed"}


def free_port(port, taken=()):
    """The first port from this one on that nothing is using."""
    while True:
        with socket.socket() as s:
            s.settimeout(0.3)
            if port not in taken and s.connect_ex(("127.0.0.1", port)) != 0:
                return port
        port += 1


def start(role, port, folder="."):
    """The hub or one dashboard, as its own process that works in its own folder."""
    env = {**os.environ, "EMPMATCH_ROLE": role, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}
    if role == "hub":
        command = ["-m", "empmatch", "serve"]
    else:
        command = ["-m", "streamlit", "run", str(APP), f"--server.port={port}", f"--theme.primaryColor={COLORS[role]}"]
    return subprocess.Popen([sys.executable, *command], cwd=folder, env=env, stdout=subprocess.DEVNULL)


def wait_for(name, process, url, seconds=60):
    stop = time.time() + seconds
    while time.time() < stop:
        if process.poll() is not None:
            raise SystemExit(f"The {name} did not start. The reason is above.")
        try:
            if requests.get(url, timeout=1).ok: return
        except requests.RequestException: pass
        time.sleep(0.2)
    raise SystemExit(f"The {name} did not start within {seconds} seconds.")


def keep_running(processes):
    """Until Ctrl+C, or until one of them stops."""
    try:
        while True:
            for name, process in processes.items():
                if process.poll() is not None:
                    raise SystemExit(f"The {name} stopped.")
            time.sleep(0.5)
    finally:
        for process in processes.values(): process.terminate()
        for process in processes.values(): process.wait()


def show(role, port):
    url = f"http://127.0.0.1:{port}"
    print(f"  {role.capitalize():<10} {url}", flush=True)
    if not os.environ.get("EMPMATCH_NO_BROWSER"): webbrowser.open(url)


def dashboard(role):
    """One side, with the keys that `setup` put in this folder."""
    port = free_port(PORTS[role])
    process = start(role, port)
    wait_for(f"{role} dashboard", process, f"http://127.0.0.1:{port}/_stcore/health")
    show(role, port)
    keep_running({f"{role} dashboard": process})


def demo():
    """All three on this machine, with new keys and made-up lists. The keys are deleted when it stops."""
    from .. import fake
    os.environ.pop("EMPMATCH_NETWORK", None)
    lists = fake.make("demo").resolve()
    ports = {}
    for role, port in PORTS.items():
        ports[role] = free_port(port, ports.values())
    privates, network = new_network(f"http://127.0.0.1:{ports['hub']}")
    with tempfile.TemporaryDirectory(prefix="empmatch-demo-", ignore_cleanup_errors=True) as folder:
        for role, private in privates.items():          # each side only ever gets its own key and its own list
            home = Path(folder) / role
            (home / "secrets").mkdir(parents=True)
            (home / "secrets" / f"{role}.json").write_text(json.dumps(private))
            (home / "network.json").write_text(json.dumps(network))
        shutil.copy(lists / "employees.csv", Path(folder) / "company" / "sample.csv")
        shutil.copy(lists / "users.csv", Path(folder) / "exchange" / "sample.csv")
        processes = {}
        try:
            for role, port in ports.items():
                processes[role] = start(role, port, Path(folder) / role)
            for role, port in ports.items():
                wait_for(role, processes[role], f"http://127.0.0.1:{port}" + ("/health" if role == "hub" else "/_stcore/health"))
        except BaseException:
            for process in processes.values(): process.terminate()
            raise
        print("The demo is running:")
        for role in ("company", "exchange"): show(role, ports[role])
        print(f"\nMade-up lists to upload:\n  Company    {lists / 'employees.csv'}\n  Exchange   {lists / 'users.csv'}")
        print("\nPress Ctrl+C to stop.", flush=True)
        keep_running(processes)
