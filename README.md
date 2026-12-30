# Employee match: proof of concept

Finds which of a company's employees also have an account on an exchange, without either side showing its list to the other or to us.

Both designs are here:

| | Option 1: scrambled clues | Option 2: split secrets |
|---|---|---|
| Who is in the middle | Server 1 only | Server 1 and server 2 |
| How it works | Both sides scramble their data with their own keys, and server 1 checks which scrambled values are identical | Every record is torn into two halves, one per server, and the servers score the pairs together |
| What the company sees | Matches, plus faint near misses | Matches only |

**Use made-up data only.** See [What is missing](#what-is-missing-before-real-data).

## The four roles

| Role | Runs on | Job |
|---|---|---|
| `hub` | Server 1 | Our server. Passes sealed files along, compares clues, does half of the scoring |
| `operator` | Server 2 | The second company. Adds the matching key, does the other half of the scoring |
| `company` | Your computer | Has the employee list, gets the results |
| `exchange` | Your computer | Has the user list |

For the test, your computer plays both the company and the exchange. In real life each would run its own copy.

## Deploy on two servers

You need two Ubuntu 24.04 servers (Intel or AMD, not ARM) with at least 2 CPUs, 8 GB of memory and 20 GB of disk, in the same region. On AWS, `t3.large` fits.

### 1. Open these ports

| Server | Port | Allow from |
|---|---|---|
| Server 1 (hub) | 8000 | Your computer |
| Server 1 (hub) | 5000 | Server 2 |
| Server 2 (operator) | 8000 | Your computer and server 1 |
| Server 2 (operator) | 5001 | Server 1 |

Also keep SSH open to yourself. If you use the servers' public addresses in step 3, allow the public address of the other server too, not just its private one or its security group.

### 2. Install, on each server

```bash
git clone YOUR_REPO_ADDRESS employee-match-poc
cd employee-match-poc
bash scripts/install_server.sh
```

Allow 10 to 15 minutes with 2 CPUs. Most of that is building the scoring toolkit, which only option 2 uses.

### 3. Make the keys, on your computer

You need Python 3.12 or newer. A Mac, Linux or Windows computer should all work (tested on Linux; on Windows, activate with `.venv\Scripts\activate`).

```bash
git clone YOUR_REPO_ADDRESS employee-match-poc
cd employee-match-poc
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m empmatch setup SERVER_1_ADDRESS SERVER_2_ADDRESS
```

### 4. Give each server its own key

Each server gets `network.json` and its own key file, and never the other server's key.

```bash
ssh ubuntu@SERVER_1_ADDRESS mkdir -p employee-match-poc/secrets
scp network.json ubuntu@SERVER_1_ADDRESS:employee-match-poc/
scp secrets/hub.json ubuntu@SERVER_1_ADDRESS:employee-match-poc/secrets/

ssh ubuntu@SERVER_2_ADDRESS mkdir -p employee-match-poc/secrets
scp network.json ubuntu@SERVER_2_ADDRESS:employee-match-poc/
scp secrets/operator.json ubuntu@SERVER_2_ADDRESS:employee-match-poc/secrets/
```

### 5. Start them

```bash
bash scripts/server.sh start hub         # on server 1
bash scripts/server.sh start operator    # on server 2
```

### 6. Check, then test, from your computer

```bash
python -m empmatch ping
python -m empmatch test both
```

`ping` checks both servers, their keys and every port in the table above, and tells you which one is wrong. `test both` makes up 200 employees and 3,000 users, runs both options through your servers and checks the answers.

For a bigger test, give the sizes: `python -m empmatch test both 1000 50000`

## Try it on one machine first

```bash
bash scripts/install_server.sh           # Ubuntu 24.04, also sets up Python
source .venv/bin/activate
python -m empmatch setup local
python -m empmatch serve hub        # terminal 1
python -m empmatch serve operator   # terminal 2
python -m empmatch test both        # terminal 3
```

To skip the slow install, run `pip install -r requirements.txt` instead and use `test 1`. Option 1 doesn't need the scoring toolkit.

## What the test proves

- **PASS** means the protected run gave exactly the same flags as running the same rules on unprotected data.
- **True matches found** compares the flags with the known answer. The rest were missed by the match rules, not by the encryption.
- Results are written to `results-option1.csv` and `results-option2.csv`.

Look in the `data` folder on either server after a run. You will find run records with counts and times, and no names, phones, addresses or IDs.

Run the automated tests with `python -m pytest`. They cover the fixed values from the specs, both full runs, tampering, forged keys, wrong roles and the small list rule. The option 2 tests are skipped if the scoring toolkit isn't installed.

## Run the two sides separately

```bash
python -m empmatch fake 200 3000                     # writes demo/employees.csv and demo/users.csv
python -m empmatch exchange demo/users.csv           # leave running
python -m empmatch company 1 demo/employees.csv      # in another terminal, 1 or 2 is the option
python -m empmatch resolve RUN_ID REFERENCE          # exchange only: who a reference stands for
```

The company never gets a name or user ID from the exchange, only a random reference. `resolve` is the hook for asking about someone's trades later.

Your own CSV files need these columns: `record_id, first_name, last_name, phone_1, phone_2, address1_line1, address1_line2, address1_zip`. A second address uses `address2_`.

## Where things are

| File | What it does |
|---|---|
| `empmatch/normalize.py`, `nicknames.txt` | Cleans up names, phones and addresses. Runs only on the company's and exchange's machines. |
| `empmatch/clues.py`, `sketch.py`, `record.py` | Turns a person into clues, similarity codes and split halves |
| `empmatch/curve.py`, `parallel.py` | Scrambling |
| `empmatch/client.py` | Everything the company and the exchange do |
| `empmatch/server.py` | Both servers. The role decides what it does. |
| `empmatch/scoring.py`, `pairs_io.py`, `scoring/empmatch_score.mpc` | The scoring the two servers do together |
| `empmatch/rules.py` | The match rules in plain code |
| `empmatch/wire.py` | Keys, signatures, sealed files and signed calls |
| `empmatch/settings.py` | Limits and sizes |
| `empmatch/fake.py` | Makes up test data |

## If something goes wrong

| You see | Do this |
|---|---|
| `Cannot reach the hub` | Check the server is running and port 8000 allows your computer's current address |
| `SCORING_PORT_BLOCKED`, or `ping` fails on port 5000 or 5001 | Open that port to the other server. Check whether it connects from its public or its private address. |
| `BAD_SIGNATURE` | The machines have different `network.json` files, or a clock is off by more than 5 minutes |
| `SCORING_NOT_INSTALLED` | Run `bash scripts/install_server.sh` on that server |
| `VERSION_MISMATCH` or `different programs` | Pull the same commit on every machine and restart the servers |
| `KEY_LOST` | The second operator restarted in the middle of a run. Start a new run. |
| Anything else | `bash scripts/server.sh logs` on both servers |

## What is missing before real data

This shows that the idea works. It is not safe for real people's records yet.

- **You control both servers.** Option 2 only protects anyone when a separate company runs server 2.
- **All keys are made on one computer.** In real use each party makes its own, and they confirm fingerprints by phone.
- **Calls use plain HTTP.** File contents are sealed and calls are signed, but add HTTPS.
- **Private keys sit in plain files.** Use a passphrase or a cloud secrets manager.
- **Limits are basic.** It refuses lists under 100 people, but does not yet limit how often a company can run or how much its list can change.
- **No review.** An independent cryptographer needs to check the design and this code.
- **Storage is files on disk,** and the hub works on one run at a time. The specs describe PostgreSQL, S3 and worker processes.
