"""Makes up an employee list and a user list with a known answer."""
import csv, random
from pathlib import Path
from .people import NICKNAMES

COLUMNS = ["record_id", "first_name", "last_name", "phone_1", "phone_2", "address1_line1", "address1_line2", "address1_zip"]


def make(folder, employees=200, users=3000, matches=None, seed=1):
    from faker import Faker                    # only needed for tests
    matches = matches or employees // 4
    look_alikes = employees // 4               # someone else at an employee's address
    R, fake = random.Random(seed), Faker("en_US")
    Faker.seed(seed)
    zips = [f"{R.randint(10000, 99999)}" for _ in range(300)]
    streets = {z: [fake.street_name() for _ in range(40)] for z in zips}
    nicknames = {}
    for short, main in NICKNAMES.items():
        nicknames.setdefault(main, []).append(short)

    def phone(): return f"{R.randint(200, 999)}{R.randint(200, 999)}{R.randint(0, 9999):04d}"
    def address():
        z = R.choice(zips)
        return [str(R.randint(1, 2400)), R.choice(streets[z]), str(R.randint(1, 40)) if R.random() < .3 else "", z]
    def person(): return {"first": fake.first_name(), "last": fake.last_name(), "phones": [phone()], "address": address()}
    def typo(t):
        if len(t) < 4: return t
        i = R.randint(1, len(t) - 2)
        return R.choice([t[:i] + t[i + 1] + t[i] + t[i + 2:], t[:i] + t[i + 1:], t[:i] + R.choice("aeiourstln") + t[i + 1:]])
    def row(i, p):                             # the same facts, typed a different way each time
        house, street, unit, z = p["address"]
        for a, b in (("Street", "St"), ("Avenue", "Ave"), ("Road", "Rd"), ("Drive", "Dr."), ("Lane", "Ln"), ("Court", "Ct")):
            if R.random() < .5: street = street.replace(a, b)
        if R.random() < .03: street = typo(street)
        ph = [R.choice([f"({x[:3]}) {x[3:6]}-{x[6:]}", f"+1{x}", f"{x[:3]}-{x[3:6]}-{x[6:]}", x]) for x in p["phones"]] + [""]
        return dict(zip(COLUMNS, [i, p["first"], p["last"], ph[0], ph[1], f"{house} {street}",
                                  R.choice(["Apt ", "#", "Unit "]) + unit if unit else "", z]))

    staff = [person() for _ in range(employees)]
    for e in staff:
        if R.random() < .3: e["phones"].append(phone())
    people, truth = [], []
    for i, e in enumerate(staff[:matches]):
        u = {"first": e["first"], "last": e["last"], "address": e["address"] if R.random() < .8 else address(),
             "phones": [R.choice(e["phones"]) if R.random() < .85 else phone()]}
        main, luck = NICKNAMES.get(u["first"].lower()), R.random()
        if luck < .15 and main: u["first"] = R.choice(nicknames[main]).title()
        elif .15 <= luck < .20: u["first"] = typo(u["first"])
        luck = R.random()
        if luck < .03: u["last"] = typo(u["last"])
        elif luck < .06: u["last"] = fake.last_name()
        people.append((u, i))
    for e in staff[matches - look_alikes // 2: matches - look_alikes // 2 + look_alikes]:
        people.append(({"first": fake.first_name(), "last": e["last"] if R.random() < .8 else fake.last_name(),
                        "phones": [e["phones"][0] if R.random() < .1 else phone()], "address": e["address"]}, None))
    while len(people) < users:
        people.append((person(), None))
    R.shuffle(people)

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    def write(name, columns, lines):
        with open(folder / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, columns); w.writeheader(); w.writerows(lines)
    write("employees.csv", COLUMNS, [row(f"E{i:05d}", e) for i, e in enumerate(staff)])
    write("users.csv", COLUMNS, [row(f"U{i:07d}", p) for i, (p, _) in enumerate(people)])
    write("truth.csv", ["employee_id", "user_id"],
          [{"employee_id": f"E{e:05d}", "user_id": f"U{i:07d}"} for i, (_, e) in enumerate(people) if e is not None])
    return folder
