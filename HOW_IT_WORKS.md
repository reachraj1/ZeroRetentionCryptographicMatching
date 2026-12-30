# How employee match works, and why it is secure

A company wants to know which of its employees also have an account on an exchange. The company won't hand over its employee list, and the exchange won't hand over its user list. This system finds the overlap without either side showing its list to the other, or to us.

Both sides lock their data with secret keys, in a way that makes equal things still look equal. A server compares the locked values.

No math background is needed. The examples use tiny numbers so you can check them with a calculator.

## Who is involved

| Role | What it has | What it does |
|---|---|---|
| Company | The employee list | Asks the question and gets the answer |
| Exchange | The user list | Agrees to each check, or refuses it |
| Hub (our server) | Only locked data | Compares values |

## Why not just use a normal hash?

A hash turns data into a fixed code, like a fingerprint. The same phone number always gives the same code, and you can't run it backwards. So why not have both sides hash their lists and compare?

**Because you can guess.** There are only about 6.4 billion possible US-style phone numbers. A computer can hash every one, build a lookup table, and read the "protected" list straight off it. Names and addresses can be guessed the same way.

The fix is to mix in a secret key, so that nobody can build that table without the key. The rest of this document is about doing that when the two sides don't share a key.

## Step 1: turn each person into clues

This happens on each side's own computer.

**Clean up.** "Dr. Jon Smith Jr." and "john smith" should match. So we drop titles, map nicknames to one name, and write phones and addresses in one standard way.

**Make clues.** A clue is a small combination of facts, such as:

- phone number + first name
- first name + last name + last 4 digits of the phone
- first name + last name + house number + ZIP

Two people who share a strong clue are probably the same person. Because there are several kinds of clue, one old phone number doesn't ruin the match.

**Allow for typos.** We cut a word into overlapping pairs of letters and see how many pairs are shared, where `_` marks the start and end:

```
smith  ->  _s  sm  mi  it  th  h_
smyth  ->  _s  sm  my  yt  th  h_

shared: 4      all different pairs: 8      similarity: 4 / 8 = 50%
```

We turn this into 16 extra "typo clues". The more alike two people's details are, the more of those 16 come out identical.

## Step 2: lock the clues and compare them

### The idea: two padlocks

Imagine a box that can take two padlocks. If I put mine on and then you add yours, the box ends up the same as if you had gone first. **The order doesn't matter.**

So each side locks its own clues, then the other side adds a second lock. Now every clue from both lists carries both locks. Two identical clues give two identical results, and anyone can see they are equal without knowing what is inside.

### The math, with small numbers

Our "lock" is: raise the number to a secret power, divide by 23, and keep the remainder. This is written `mod 23`.

Say both sides have the same clue, and it becomes the number **3**. The company's secret key is **3** and the exchange's is **5**.

| | First lock | Second lock |
|---|---|---|
| Company's clue | 3^3 mod 23 = **4** (company) | 4^5 mod 23 = **12** (exchange) |
| Exchange's clue | 3^5 mod 23 = **13** (exchange) | 13^3 mod 23 = **12** (company) |

Both end at **12**, so the clues match. It works because (3^3)^5 and (3^5)^3 are both 3^15.

If the exchange's clue had been a different one, say **2**, it would end at **16**. That isn't 12, so there is no match.

**Why can't someone undo it?** Going forward is easy. Going backward means finding the secret power, and with large enough numbers no known method can do that in a realistic time on today's computers. With 23 you could try every key. The real system uses a curve called Ristretto255, where the number of possible keys has 76 digits.

### What happens in a run

1. The company locks its clues and sends them to the exchange, through the hub.
2. The exchange adds its lock and sends those to the hub.
3. The exchange locks its own clues and sends them to the company, through the hub.
4. The company adds its lock and sends those to the hub.
5. The hub looks for equal values in the two double-locked lists.
6. For each match, the company gets a random reference such as `a91f...`, never a name or user ID.

The company then applies the match rules. For example, matching on name + house number + ZIP is "likely", while name + last 4 digits of the phone alone is "review".

Both keys are new for every run, so locked values from one run can't be compared with another.

## Why it is secure

### What each party sees

| Party | What it sees |
|---|---|
| **Company** | Matches, plus near misses, as random references |
| **Exchange** | That a check happened, and its size. Not who matched |
| **Hub** | Locked values, and how many are equal |

Nobody but the company sees an employee's details, and nobody but the exchange sees a user's.

### What an attacker would have to do

| Attack | What stops it |
|---|---|
| Steal the data on the hub | It is locked, and it is deleted after the run |
| Guess every phone number and compare | You need the secret keys, which never leave their owners |
| Listen to the network | Files are sealed so only the intended reader can open them |
| Change a file or pretend to be someone | Every file and call is signed, and a bad signature is refused |
| Replay an old message | Calls are time-stamped, and each works only once |
| Compare results between runs | Keys and references are new every run |
| Learn the exact number of clues | Clue lists are padded with fakes, up to the next 1,000 or 10,000 |
| Check a tiny list to target one person | The exchange refuses lists that say they have under 100 people |

### What you still have to trust

Security here means "safe as long as certain parties don't team up".

**The hub and the exchange must not work together.** Together they could see which users matched, and test guesses about employees.

## What it does not protect against

**Limits of the idea itself**

- **The company sees near misses.** It gets a reference for every user who shares even one clue with an employee. Its own software drops the weak ones, so a changed copy could keep them.
- **A match is information.** The company learns that a matched employee has an account. That is the purpose, but it is still sensitive.
- **The company could lie about its list.** It could add people who aren't employees. It must sign a statement that they are, but the math can't check that.
- **Some sizes are visible.** For example, the number of employees is sent openly with the request.
- **Matching isn't perfect.** In one test with made-up data, it found 49 of 50 true matches and gave 1 wrong flag. A flag is a reason to look, not proof.
- **Future quantum computers.** A large enough one could break the locks and the sealed files. None exists today.

**Limits of this test version**

- All the keys are made on one computer, and are stored in plain files.
- Calls use HTTP rather than HTTPS.
- Nothing limits how often a company can run checks.
- No independent cryptographer has reviewed it.

**Use made-up data only until these are fixed.**

## How to explain it to someone

**In 30 seconds:**

> Two companies want to know which people are on both of their lists, without showing each other the lists. Each side puts its own padlock on every entry, and then the other side's padlock too. Matching entries still look identical, so a server can spot them without opening anything. Only the company asking gets the answer.

**Questions you may get:**

**Can you see our data?**
Not from what our server holds. We only get locked values.

**What if you get hacked?**
The attacker gets the same locked values, and only for runs that haven't finished.

**Couldn't someone just guess names until one matches?**
Not without the secret keys. That is the weakness of plain hashing, and it is why we use keys.

**Does the exchange find out who works for the company?**
No. It is only told that a check happened and how big it was.

## Words you may hear

| Term | Plain meaning |
|---|---|
| Private set intersection | Finding what two lists share without showing the lists |
| Elliptic curve, Ristretto255 | The number system behind the padlocks |
| Diffie-Hellman | The "order of the locks doesn't matter" trick |
| MinHash | The method that gives similar words similar codes |
| Semi-honest | Follows the steps, but may be curious about what it sees |

## Where this is in the code

| Topic | File |
|---|---|
| Clean-up and clues | `empmatch/normalize.py`, `empmatch/clues.py` |
| Locks | `empmatch/curve.py` |
| Match rules | `empmatch/rules.py` |
| Comparing | `empmatch/server.py` |
| Signing and sealing | `empmatch/wire.py` |
