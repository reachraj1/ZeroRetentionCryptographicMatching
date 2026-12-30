"""Commands. Run `python -m empmatch` to see them."""
import csv, json, sys, threading, time
from pathlib import Path

HELP = """
Set up once, on your own computer:
  python -m empmatch setup HUB_ADDRESS     make keys and network.json
  python -m empmatch setup local           same, for a test on one machine

On the server:
  python -m empmatch serve

From your own computer:
  python -m empmatch ping                  check the hub and its keys
  python -m empmatch test                  full test with made-up people
  python -m empmatch test 500 20000        same, with 500 employees and 20,000 users

With a screen for each side:
  python -m empmatch demo                  hub and both dashboards on this machine, with made-up lists
  python -m empmatch dashboard company     only one side, using the keys from setup (or: dashboard exchange)

The two sides separately:
  python -m empmatch fake 200 3000         write made-up lists to demo/
  python -m empmatch exchange FILE         answer runs until you press Ctrl+C
  python -m empmatch company FILE          start a run, write results.csv
  python -m empmatch resolve RUN REFERENCE exchange only: which user a reference stands for
"""


def setup(args):
    from .wire import new_network, fingerprint
    if len(args) != 1:
        raise SystemExit("Give the hub's address, or the word local.\n" + HELP)
    if Path("secrets").exists():
        raise SystemExit("The folder secrets already exists. Delete it and network.json first if you want new keys.")
    address = "127.0.0.1" if args[0] == "local" else args[0]
    privates, network = new_network(f"http://{address}:8000")
    Path("secrets").mkdir(mode=0o700)
    for role, private in privates.items():
        path = Path("secrets") / f"{role}.json"
        path.write_text(json.dumps(private, indent=1))
        path.chmod(0o600)
    Path("network.json").write_text(json.dumps(network, indent=1))
    print("Made network.json (public, copy it to the server) and these private keys:")
    print("  secrets/hub.json       copy to the server only")
    print("  secrets/company.json   stays here")
    print("  secrets/exchange.json  stays here")
    print(f"Fingerprint of the hub: {fingerprint(network['hub'])}")


def serve():
    import uvicorn
    from .server import build
    from .wire import load_network
    address, port = load_network()["hub"]["url"].removeprefix("http://").rsplit(":", 1)
    print(f"hub listening on port {port}", flush=True)
    # a hub that only this machine uses should not be open to the network
    host = "127.0.0.1" if address == "127.0.0.1" else "0.0.0.0"
    uvicorn.run(build("data/hub"), host=host, port=int(port), log_level="warning")


def ping():
    from . import wire
    network, ok = wire.load_network(), True
    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("PASS  " if good else "FAIL  ") + text)
    try:
        r = wire.requests.get(network["hub"]["url"] + "/health", timeout=8).json()
    except (wire.requests.RequestException, ValueError):
        line(False, f"no answer at {network['hub']['url']}. Start the hub, and open that port to this computer.")
    else:
        line(r["fingerprint"] == wire.fingerprint(network["hub"]), "the hub is running with the right key")
        for role in ("company", "exchange"):
            try:
                wire.Api(wire.load_identity(role), network).json("GET", "/runs")
                line(True, f"the hub accepts calls signed by the {role}")
            except wire.WireError as e:
                line(False, f"calls signed by the {role}: {e}")
    print("Everything is ready." if ok else "Fix the FAIL lines, then run ping again.")
    return ok


def test(args):
    from . import fake, wire
    from .client import Company, Exchange, resolve, save_results
    from .people import load_people
    from .rules import unprotected_answer
    if len(args) not in (0, 2):
        raise SystemExit("Say test, or give both sizes: test 500 20000")
    employees, users = (int(x) for x in args or (200, 3000))
    folder = fake.make("demo", employees, users)
    truth = {(r["employee_id"], r["user_id"]) for r in csv.DictReader(open(folder / "truth.csv"))}
    print(f"Made up {employees:,} employees and {users:,} users. {len(truth)} people are on both lists.\n")

    network, problem = wire.load_network(), []
    exchange = Exchange(wire.load_identity("exchange"), network, load_people(folder / "users.csv"),
                        lambda t: print("  exchange:", t, flush=True))
    company = Company(wire.load_identity("company"), network, load_people(folder / "employees.csv"),
                      lambda t: print("  company: ", t, flush=True))
    def answer():
        try: exchange.serve(runs=1)
        except Exception as e:
            problem.append(e)
    side = threading.Thread(target=answer, daemon=True)
    side.start()

    t0 = time.time()
    run_id, flags = company.start()
    save_results("results.csv", run_id, flags)
    side.join(30)                               # the exchange writes its reference table last
    # only this test can look up references, because it plays both sides
    got = {(f["employee_id"], resolve(run_id, f["reference"])): f["level"] for f in flags}
    same = got == unprotected_answer(company.people, exchange.people)
    right = {p: l for p, l in got.items() if p in truth}
    likely = sum(l == "LIKELY" for l in right.values())
    print(f"\n  {'PASS' if same else 'FAIL'}  the protected answer {'is identical to' if same else 'differs from'} the unprotected one")
    print(f"  True matches found   {len(right)} of {len(truth)}  ({likely} likely, {len(right) - likely} to review)")
    print(f"  Wrong flags          {len(got) - len(right)}")
    print(f"  Time                 {time.time() - t0:.0f} seconds")
    for k, v in company.hub.json("GET", f"/runs/{run_id}")["stats"].items():
        print(f"  {k.replace('_', ' ').capitalize():<20} {v:,}")
    print("  Results are in results.csv\n")
    if problem:
        print("The exchange side had a problem:", problem[0])
    good = same and not problem
    print("TEST PASSED" if good else "SOMETHING FAILED")
    return good


def main():
    args = sys.argv[1:]
    if not args:
        return print(HELP)
    name, rest = args[0], args[1:]
    from . import wire
    from .people import FileProblem, load_people
    try:
        if name == "setup": setup(rest)
        elif name == "serve" and not rest: serve()
        elif name == "ping": sys.exit(0 if ping() else 1)
        elif name == "test": sys.exit(0 if test(rest) else 1)
        elif name == "demo" and not rest:
            from .dashboard.launch import demo
            demo()
        elif name == "dashboard" and rest in (["company"], ["exchange"]):
            from .dashboard.launch import dashboard
            dashboard(rest[0])
        elif name == "fake":
            from . import fake
            sizes = [int(x) for x in rest] or [200, 3000]
            print("Wrote employees.csv, users.csv and truth.csv to", fake.make("demo", *sizes))
        elif name == "exchange" and rest:
            from .client import Exchange
            Exchange(wire.load_identity("exchange"), wire.load_network(), load_people(rest[0])).serve()
        elif name == "company" and len(rest) == 1:
            from .client import Company, save_results
            save_results("results.csv", *Company(wire.load_identity("company"), wire.load_network(), load_people(rest[0])).start())
            print("Wrote results.csv")
        elif name == "resolve" and len(rest) == 2:
            from .client import resolve
            print(resolve(*rest) or "That reference is not in this run")
        else: print(HELP); sys.exit(2)
    except (wire.WireError, FileProblem) as e:
        raise SystemExit(f"Stopped: {e}")
    except KeyboardInterrupt:
        print("\nStopped")


if __name__ == "__main__":
    main()
