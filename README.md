# Employee match: proof of concept

Finds which of a company's employees also have an account on an exchange, without either side showing its list to the other or to us.

Both sides scramble their data with their own secret keys, and our server checks which scrambled values are identical. The company sees matches, plus faint near misses, as random references. [HOW_IT_WORKS.md](HOW_IT_WORKS.md) explains the method and why it is secure.

**Use made-up data only.** See [What is missing](#what-is-missing-before-real-data).

## The three roles

| Role | Runs on | Job |
|---|---|---|
| `hub` | The server | Passes sealed files along and compares scrambled clues |
| `company` | Your computer | Has the employee list, gets the results |
| `exchange` | Your computer | Has the user list |

For the test, your computer plays both the company and the exchange. In real life each would run its own copy.

## Try it on one machine first

You need Python 3.12 or newer. On Windows, activate with `.venv\Scripts\activate`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m empmatch setup local
python -m empmatch serve            # terminal 1
python -m empmatch test             # terminal 2
```

## Demo it with a screen for each side

```bash
pip install -r requirements-dashboard.txt
python -m empmatch demo
```

This starts the hub and two dashboards on your machine, and opens both in your browser. Each dashboard is its own server, with its own key and its own list.

| Dashboard | Address |
|---|---|
| Company | http://127.0.0.1:8501 |
| Exchange | http://127.0.0.1:8502 |

If a port is taken it uses the next free one and prints the address. Put the two windows side by side, then:

1. **Both sides:** upload a list, or press **Use the made-up list**. The files to upload are `demo/employees.csv` and `demo/users.csv`.
2. **Company:** press **Ask the exchange**.
3. **Exchange:** press **Accept and match**. Nothing is compared before this.
4. **Both sides:** watch **Where the data is**. It shows what each side and the hub hold, and which locks are on it.
5. **Company:** the matches appear, with a download button.
6. **Exchange:** paste a reference from the company's matches into **Look up a reference** to see which user it stands for.

With the made-up lists the matching takes about half a minute. Press Ctrl+C to stop, which also deletes the demo's keys.

To run one side against a hub that is already set up, use `python -m empmatch dashboard company` or `python -m empmatch dashboard exchange`. The dashboards have no login, so they only accept visits from the machine they run on.

## Deploy on a server

You need one Ubuntu 24.04 server. Open port 8000 to your computer, and keep SSH open to yourself.

### 1. Install, on the server

```bash
git clone YOUR_REPO_ADDRESS employee-match-poc
cd employee-match-poc
bash scripts/install_server.sh
```

### 2. Make the keys, on your computer

```bash
git clone YOUR_REPO_ADDRESS employee-match-poc
cd employee-match-poc
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m empmatch setup SERVER_ADDRESS
```

### 3. Give the server its key

The server gets `network.json` and its own key file, and never the other keys.

```bash
ssh ubuntu@SERVER_ADDRESS mkdir -p employee-match-poc/secrets
scp network.json ubuntu@SERVER_ADDRESS:employee-match-poc/
scp secrets/hub.json ubuntu@SERVER_ADDRESS:employee-match-poc/secrets/
```

### 4. Start it, on the server

```bash
bash scripts/server.sh start
```

### 5. Check, then test, from your computer

```bash
python -m empmatch ping
python -m empmatch test
```

`ping` checks that the hub is running with the right key and accepts calls from both sides. `test` makes up 200 employees and 3,000 users, runs a full match through the server and checks the answer.

For a bigger test, give the sizes: `python -m empmatch test 1000 20000`

## What the test proves

- **PASS** means the protected run gave exactly the same flags as running the same rules on unprotected data.
- **True matches found** compares the flags with the known answer. The rest were missed by the match rules, not by the encryption.
- Results are written to `results.csv`.

Look in the `data` folder on the server after a run. You will find run records with counts and times, and no names, phones, addresses or IDs.

Run the automated tests with `python -m pytest`, after installing `requirements-dashboard.txt`. They cover the fixed values from the specs, a full run, tampering, forged keys, wrong roles, the small list rule, and a full match through both dashboards.

## Run the two sides separately

```bash
python -m empmatch fake 200 3000                     # writes demo/employees.csv and demo/users.csv
python -m empmatch exchange demo/users.csv           # leave running
python -m empmatch company demo/employees.csv        # in another terminal
python -m empmatch resolve RUN_ID REFERENCE          # exchange only: who a reference stands for
```

The company never gets a name or user ID from the exchange, only a random reference. `resolve` is the hook for asking about someone's trades later.

Your own CSV files need these columns: `record_id, first_name, last_name, phone_1, phone_2, address1_line1, address1_line2, address1_zip`. A second address uses `address2_`.

## Where things are

| File | What it does |
|---|---|
| `empmatch/people.py`, `normalize.py`, `nicknames.txt` | Reads a data file and cleans up names, phones and addresses. Runs only on the company's and exchange's machines. |
| `empmatch/clues.py` | Turns a person into clues |
| `empmatch/curve.py`, `parallel.py` | Scrambling |
| `empmatch/client.py` | Everything the company and the exchange do |
| `empmatch/server.py` | The hub |
| `empmatch/rules.py` | The match rules |
| `empmatch/wire.py` | Keys, signatures, sealed files and signed calls |
| `empmatch/dashboard/` | The two dashboards: `launch.py` starts them, `desk.py` does the work behind a page, `page.py` draws it |
| `empmatch/settings.py` | Limits, sizes and the list of files sent in a run |
| `empmatch/fake.py` | Makes up test data |

## If something goes wrong

| You see | Do this |
|---|---|
| `Cannot reach the hub` | Check the server is running and port 8000 allows your computer's current address |
| `BAD_SIGNATURE` | The machines have different `network.json` files, or a clock is off by more than 5 minutes |
| `VERSION_MISMATCH` | Pull the same commit on every machine and restart the server |
| Anything else | `bash scripts/server.sh logs` on the server |

## What is missing before real data

This shows that the idea works. It is not safe for real people's records yet.

- **All keys are made on one computer.** In real use each party makes its own, and they confirm fingerprints by phone.
- **Calls use plain HTTP.** File contents are sealed and calls are signed, but add HTTPS.
- **Private keys sit in plain files.** Use a passphrase or a cloud secrets manager.
- **Limits are basic.** It refuses lists under 100 people, but does not yet limit how often a company can run or how much its list can change.
- **No review.** An independent cryptographer needs to check the design and this code.
- **Storage is files on disk,** and the hub works on one run at a time. The specs describe PostgreSQL, S3 and worker processes.
