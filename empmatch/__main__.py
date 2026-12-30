"""Commands. Run `python -m empmatch` to see them."""
import csv, json, sys, threading, time, traceback
from pathlib import Path

HELP = """
Set up once, on your own computer:
  python -m empmatch setup HUB_ADDRESS OPERATOR_ADDRESS   make keys and network.json
  python -m empmatch setup local                          same, for a test on one machine

On the servers:
  python -m empmatch serve hub
  python -m empmatch serve operator

From your own computer:
  python -m empmatch ping                  check both servers and the link between them
  python -m empmatch test 1                full test of option 1 with made-up people
  python -m empmatch test 2                full test of option 2 with made-up people
  python -m empmatch test both 500 20000   both, with 500 employees and 20,000 users

The two sides separately:
  python -m empmatch fake 200 3000         write made-up lists to demo/
  python -m empmatch exchange FILE         answer runs until you press Ctrl+C
  python -m empmatch company 1 FILE        start a run with option 1 (or 2), write results.csv
  python -m empmatch resolve RUN REFERENCE exchange only: which user a reference stands for
"""


def setup(args):
    from .wire import ROLES, new_identity, fingerprint
    if not args:
        raise SystemExit("Give two addresses, or the word local.\n" + HELP)
    if Path("secrets").exists():
        raise SystemExit("The folder secrets already exists. Delete it and network.json first if you want new keys.")
    if args[0] == "local":
        args = ["127.0.0.1", "127.0.0.1"]
    if len(args) != 2:
        raise SystemExit("Give both addresses: the hub first, then the second operator.")
    hub, operator = args
    network = {}
    Path("secrets").mkdir(mode=0o700)
    for role in ROLES:
        private, network[role] = new_identity(role)
        path = Path("secrets") / f"{role}.json"
        path.write_text(json.dumps(private, indent=1))
        path.chmod(0o600)
    network["hub"].update(url=f"http://{hub}:8000", scoring=f"{hub}:5000")
    network["operator"].update(url=f"http://{operator}:{8001 if hub == operator else 8000}", scoring=f"{operator}:5001")
    Path("network.json").write_text(json.dumps(network, indent=1))
    print("Made network.json (public, copy it to both servers) and these private keys:")
    print("  secrets/hub.json       copy to server 1 only")
    print("  secrets/operator.json  copy to server 2 only")
    print("  secrets/company.json   stays here")
    print("  secrets/exchange.json  stays here")
    for role in ("hub", "operator"):
        print(f"Fingerprint of the {role}: {fingerprint(network[role])}")


def serve(args):
    import uvicorn
    from .server import build
    from .wire import load_network
    if args not in (["hub"], ["operator"]):
        raise SystemExit("Say which one: serve hub, or serve operator")
    port = int(load_network()[args[0]]["url"].rsplit(":", 1)[1])
    print(f"{args[0]} listening on port {port}", flush=True)
    uvicorn.run(build(args[0], "data"), host="0.0.0.0", port=port, log_level="warning")


def ping(args):
    from . import wire
    network, ok = wire.load_network(), True
    me = wire.load_identity("company")
    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("PASS  " if good else "FAIL  ") + text)
    found = {}
    for name in ("hub", "operator"):
        try:
            r = wire.requests.get(network[name]["url"] + "/health", timeout=8).json()
        except (wire.requests.RequestException, ValueError):
            line(False, f"{name}: no answer at {network[name]['url']}. Start it, and open that port to this computer.")
            continue
        line(r["role"] == name and r["fingerprint"] == wire.fingerprint(network[name]), f"{name}: running with the right key")
        line(r["scoring"], f"{name}: scoring program installed (only needed for option 2)")
        found[name] = r
    if len(found) == 2:
        try:
            r = wire.Api(me, network, "hub").json("POST", "/check", timeout=90)
            line(True, "hub can call the second operator")
            line(r["operator_reaches_hub"], f"second operator can reach {network['hub']['scoring']} for scoring")
            line(r["hub_reaches_operator"], f"hub can reach {network['operator']['scoring']} for scoring")
        except wire.WireError as e:
            line(False, f"hub cannot call the second operator: {e}")
    print("Everything is ready." if ok else "Fix the FAIL lines, then run ping again.")
    return ok


def test(args):
    from . import fake, wire
    from .client import Company, Exchange, resolve
    from .people import load_people
    from .rules import unprotected_answer
    which = args[0] if args else "both"
    if which not in ("1", "2", "both"):
        raise SystemExit("Say test 1, test 2 or test both")
    employees, users = (int(args[1]), int(args[2])) if len(args) > 2 else (200, 3000)
    folder = fake.make("demo", employees, users)
    truth = {(r["employee_id"], r["user_id"]) for r in csv.DictReader(open(folder / "truth.csv"))}
    options = [1, 2] if which == "both" else [int(which)]
    print(f"Made up {employees:,} employees and {users:,} users. {len(truth)} people are on both lists.\n")

    network, problem = wire.load_network(), []
    exchange = Exchange(wire.load_identity("exchange"), network, folder / "users.csv",
                        lambda t: print("  exchange:", t, flush=True))
    company = Company(wire.load_identity("company"), network, folder / "employees.csv",
                      lambda t: print("  company: ", t, flush=True))
    def answer():
        try: exchange.serve(runs=len(options))
        except Exception as e:
            problem.append(e)
    threading.Thread(target=answer, daemon=True).start()

    good = True
    for option in options:
        print(f"Option {option}")
        t0 = time.time()
        run_id, flags = company.start(option, f"results-option{option}.csv")
        got = {}
        for f in flags:                         # only this test can do this, because it plays both sides
            for _ in range(50):
                try: user = resolve(run_id, f["reference"]); break
                except SystemExit: time.sleep(0.1)
            got[f["employee_id"], user] = f["level"]
        expected = unprotected_answer(option, load_people(folder / "employees.csv"), load_people(folder / "users.csv"))
        same = got == expected
        good = good and same
        right = {p: l for p, l in got.items() if p in truth}
        likely = sum(l == "LIKELY" for l in right.values())
        print(f"\n  {'PASS' if same else 'FAIL'}  the protected answer {'is identical to' if same else 'differs from'} the unprotected one")
        print(f"  True matches found   {len(right)} of {len(truth)}  ({likely} likely, {len(right) - likely} to review)")
        print(f"  Wrong flags          {len(got) - len(right)}")
        print(f"  Time                 {time.time() - t0:.0f} seconds")
        stats = company.hub.json("GET", f"/runs/{run_id}")["stats"] or {}
        for k, v in stats.items():
            print(f"  {k.replace('_', ' ').capitalize():<20} {v:,}")
        print(f"  Results are in results-option{option}.csv\n")
    if problem:
        print("The exchange side had a problem:", problem[0])
        good = False
    print("ALL TESTS PASSED" if good else "SOMETHING FAILED")
    return good


def main():
    args = sys.argv[1:]
    if not args:
        return print(HELP)
    name, rest = args[0], args[1:]
    from . import wire
    try:
        if name == "setup": setup(rest)
        elif name == "serve": serve(rest)
        elif name == "ping": sys.exit(0 if ping(rest) else 1)
        elif name == "test": sys.exit(0 if test(rest) else 1)
        elif name == "fake":
            from . import fake
            sizes = [int(x) for x in rest] or [200, 3000]
            print("Wrote employees.csv, users.csv and truth.csv to", fake.make("demo", *sizes))
        elif name == "exchange" and rest:
            from .client import Exchange
            Exchange(wire.load_identity("exchange"), wire.load_network(), rest[0]).serve()
        elif name == "company" and len(rest) == 2 and rest[0] in ("1", "2"):
            from .client import Company
            Company(wire.load_identity("company"), wire.load_network(), rest[1]).start(int(rest[0]))
            print("Wrote results.csv")
        elif name == "resolve" and len(rest) == 2:
            from .client import resolve
            print(resolve(*rest) or "That reference is not in this run")
        else: print(HELP); sys.exit(2)
    except wire.WireError as e:
        raise SystemExit(f"Stopped: {e}")
    except KeyboardInterrupt:
        print("\nStopped")


if __name__ == "__main__":
    main()
