# How employee match works, and why it is secure

A company wants to know which of its employees also have an account on an exchange. The company won't hand over its employee list, and the exchange won't hand over its user list. This system finds the overlap without either side showing its list to the other, or to us.

There are two designs:

- **Option 1, scrambled clues.** Both sides lock their data with secret keys in a way that makes equal things still look equal. A server compares the locked values.
- **Option 2, split secrets.** Every record is torn into two halves that are meaningless alone. Two servers, run by different companies, work out the answer together without either one seeing a record.

No math background is needed. The examples use tiny numbers so you can check them with a calculator.

## Who is involved

| Role | What it has | What it does |
|---|---|---|
| Company | The employee list | Asks the question and gets the answer |
| Exchange | The user list | Agrees to each check, or refuses it |
| Hub (server 1) | Only locked or split data | Compares values |
| Second operator (server 2) | Only locked or split data | Option 2 only: adds its own key and does half of the scoring |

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

Option 1 turns this into 16 extra "typo clues". The more alike two people's details are, the more of those 16 come out identical.

Option 2 turns each word into a row of 128 bits (zeros and ones), called a sketch. Similar words give similar rows, so we count the positions that differ. These are real results from the code:

| Compared | Bits that differ, out of 128 |
|---|---|
| smith and smith | 0 |
| johnson and johnston | 22 |
| smith and smyth | 34 |
| smith and garcia | 70 |

For last names, 40 or fewer counts as similar. Unrelated words land near 64, which is what coin flips would give.

## Option 1: scrambled clues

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

## Option 2: split secrets

Option 1 shows the company faint near misses as well as matches. Option 2 fixes that by keeping even the scoring hidden.

### The idea: tear the record in half

Take a secret, `1011`. Flip a coin four times to get a random row, say `0110`. Now combine them with one rule: **same gives 0, different gives 1**. This is called XOR.

```
secret         1 0 1 1
random half    0 1 1 0      -> goes to server 1
other half     1 1 0 1      -> goes to server 2
```

Put the halves together with the same rule and the secret comes back. But **one half alone tells you nothing**. For any secret you can name, there is a matching other half that would produce it, and all are equally likely.

This doesn't depend on a hard math problem. No computer, however fast, can get the record from one half.

### Part A: find pairs worth comparing

Comparing every employee with every user would be too slow, so we first find pairs that share at least one clue. This uses locks again, but with one that can be **removed**:

1. Each side locks its clues with its own key and sends them to the second operator.
2. The second operator adds its lock and sends them back.
3. Each side takes its own lock off. Only the operator's lock is left.
4. Each side sends the results to the hub, which looks for equal values.

With small numbers, for clue 3, company key 3, exchange key 7 and operator key 5:

| | Own lock | Operator's lock | Own lock removed |
|---|---|---|---|
| Company | 3^3 mod 23 = 4 | 4^5 mod 23 = 12 | 12^4 mod 23 = **13** |
| Exchange | 3^7 mod 23 = 2 | 2^5 mod 23 = 9 | 9^8 mod 23 = **13** |

Both end at **13**, which is 3^5, the clue under only the operator's lock. (Powers 4 and 8 are the "undo" keys for 3 and 7.)

The operator never sees a clue without someone else's lock on it. The hub can compare the results but doesn't have the operator's key, so it can't test guesses. The operator deletes that key before scoring starts.

### Part B: score the pairs without seeing them

Each server now holds half of every record. They need to answer questions like "is the phone the same, and is the name similar?"

**Comparing is free.** XOR gives 0 where two bits are the same. Each server XORs its half of the employee with its half of the user, and ends up with half of the *difference*. They don't need to talk to each other.

**"And" needs teamwork.** To work out "A and B" when each server has only half of A and half of B, they use throwaway random bits:

1. The servers prepare hidden random bits x and y, and the answer to "x and y", all split in half.
2. They reveal only "A XOR x" and "B XOR y". Because x and y are random, these look like coin flips and say nothing about A or B.
3. From those, each server works out its half of "A and B".

The random bits are used once and thrown away. Any calculation can be built from XOR and AND, including counting differing bits and checking "40 or fewer". So the full match rules can run this way.

The program that does this is MP-SPDZ, an open source research toolkit.

**The answer is split too.** Neither server learns who matched. Each sends its half to the company, and only the company can join them. For pairs that did not match, the halves join to all zeros, so the company learns nothing about them.

## Why it is secure

### What each party sees

| | Option 1 | Option 2 |
|---|---|---|
| **Company** | Matches, plus near misses, as random references | Matches only, as random references |
| **Exchange** | That a check happened, and its size. Not who matched | The same |
| **Hub** | Locked values, and how many are equal | Locked values, meaningless halves, and which random references share a clue |
| **Second operator** | Not used | Locked values, meaningless halves, and the random references being compared |

Nobody but the company sees an employee's details, and nobody but the exchange sees a user's.

### What an attacker would have to do

| Attack | What stops it |
|---|---|
| Steal the data on one server | It is locked or split, and it is deleted after the run |
| Guess every phone number and compare | You need the secret keys, which never leave their owners |
| Listen to the network | Files are sealed so only the intended reader can open them |
| Change a file or pretend to be someone | Every file and call is signed, and a bad signature is refused |
| Replay an old message | Calls are time-stamped, and each works only once |
| Compare results between runs | Keys and references are new every run |
| Learn the exact number of clues | Clue lists are padded with fakes, up to the next 1,000 or 10,000 |
| Check a tiny list to target one person | The exchange refuses lists that say they have under 100 people |

### What you still have to trust

Security here means "safe as long as certain parties don't team up".

- **Option 1: the hub and the exchange must not work together.** Together they could see which users matched, and test guesses about employees.
- **Option 2: the two servers must not work together.** Together they could join the halves and read every record. That is why a separate company must run server 2.
- **Option 2: both servers must run the real program.** The scoring method protects against a server that is curious, not one that cheats by changing the steps.

## What it does not protect against

**Limits of the idea itself**

- **A match is information.** The company learns that a matched employee has an account. That is the purpose, but it is still sensitive.
- **The company could lie about its list.** It could add people who aren't employees. It must sign a statement that they are, but the math can't check that.
- **Some sizes are visible.** For example, the number of employees is sent openly with the request.
- **Matching isn't perfect.** In one test with made-up data, option 1 found 49 of 50 true matches and gave 1 wrong flag. A flag is a reason to look, not proof.
- **Future quantum computers.** A large enough one could break the locks and the sealed files. None exists today.

**Limits of this test version**

- One person controls both servers, so the option 2 promise doesn't hold yet.
- All the keys are made on one computer, and are stored in plain files.
- Calls use HTTP rather than HTTPS.
- Nothing limits how often a company can run checks.
- No independent cryptographer has reviewed it.

**Use made-up data only until these are fixed.**

## How to explain it to someone

**In 30 seconds:**

> Two companies want to know which people are on both of their lists, without showing each other the lists. In the first version, each side puts its own padlock on every entry, and then the other side's padlock too. Matching entries still look identical, so a server can spot them without opening anything. In the second version, we tear every record into two random halves and give them to two separate companies. Each half is meaningless alone, but together they can work out who matches. Only the company asking gets the answer.

**Questions you may get:**

**Can you see our data?**
Not from what our server holds. We only get locked values or random-looking halves. In option 2, that depends on a separate company running the second server.

**What if you get hacked?**
The attacker gets the same locked values or halves. In option 2, they would also have to break into the other company during the same run.

**Couldn't someone just guess names until one matches?**
Not without the secret keys. That is the weakness of plain hashing, and it is why we use keys.

**Does the exchange find out who works for the company?**
No. It is only told that a check happened and how big it was.

**Which option is better?**
Option 2 reveals less, but needs a second independent company. Option 1 is simpler and faster to set up, but shows the company some near misses.

## Words you may hear

| Term | Plain meaning |
|---|---|
| Private set intersection | Finding what two lists share without showing the lists |
| Elliptic curve, Ristretto255 | The number system behind the padlocks |
| Diffie-Hellman | The "order of the locks doesn't matter" trick |
| Oblivious PRF | Getting someone to add their lock without them seeing what's inside |
| Secret sharing | Tearing data into halves that are meaningless alone |
| Multi-party computation | Several computers working out an answer on data none of them can see |
| MinHash | The method that gives similar words similar codes |
| Semi-honest | Follows the steps, but may be curious about what it sees |

## Where this is in the code

| Topic | File |
|---|---|
| Clean-up and clues | `empmatch/normalize.py`, `empmatch/clues.py` |
| Typo sketches | `empmatch/sketch.py` |
| Locks | `empmatch/curve.py` |
| Splitting records | `empmatch/record.py` |
| Match rules | `empmatch/rules.py` |
| Joint scoring | `scoring/empmatch_score.mpc`, `empmatch/pairs_io.py` |
| Signing and sealing | `empmatch/wire.py` |
