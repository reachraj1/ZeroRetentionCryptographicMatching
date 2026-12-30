# empmatch/normalize.py
import re, unicodedata

TITLES = {"mr","mrs","ms","miss","dr","prof","rev","hon"}
SUFFIXES = {"jr","sr","ii","iii","iv","v","phd","md","esq","cpa"}
STREETS = {"street":"st","str":"st","avenue":"ave","av":"ave","boulevard":"blvd",
  "road":"rd","drive":"dr","lane":"ln","court":"ct","place":"pl","terrace":"ter",
  "circle":"cir","parkway":"pkwy","highway":"hwy","square":"sq","trail":"trl",
  "way":"way","plaza":"plz","crossing":"xing"}
DIRECTIONS = {"north":"n","south":"s","east":"e","west":"w","northeast":"ne",
  "northwest":"nw","southeast":"se","southwest":"sw"}
ORDINALS = {"first":"1st","second":"2nd","third":"3rd","fourth":"4th","fifth":"5th",
  "sixth":"6th","seventh":"7th","eighth":"8th","ninth":"9th","tenth":"10th"}
WORDS = {**STREETS, **DIRECTIONS, **ORDINALS}
UNITS = {"apt","apartment","unit","suite","ste","fl","floor","rm","room","#"}

def load_nicknames(text):              # lines like "john:jon,johnny,jack"
    table = {}
    for line in text.split():
        main, others = line.split(":")
        for n in [main] + others.split(","): table[n] = main
    return table

def fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"['\u2019`.]", "", s.replace("&", " and "))
    return re.sub(r"[^a-z0-9#]+", " ", s).strip()

def norm_phone(p):
    p = re.split(r"(?:ext\.?|x|#)\s*\d+\s*$", (p or "").strip().lower())[0]
    d = re.sub(r"[^0-9]", "", p)
    if p.startswith("+") and not d.startswith("1"):
        return "+" + d if 8 <= len(d) <= 15 else None
    if len(d) == 11 and d[0] == "1": d = d[1:]
    if len(d) != 10 or d[0] in "01" or d[3] in "01" or len(set(d)) == 1: return None
    return "+1" + d

def norm_name(first, last, nicknames):
    f = [t for t in fold(first).replace("#", " ").split() if t not in TITLES]
    l = fold(last).replace("#", " ").split()
    while len(l) > 1 and l[-1] in SUFFIXES: l.pop()
    f0 = f[0] if f else ""
    return {"first": nicknames.get(f0, f0), "last": "".join(l)}

def norm_zip(z):
    z = re.sub(r"[^0-9]", "", str(z or ""))
    if len(z) in (4, 8): z = "0" + z       # leading zero lost in a spreadsheet
    return z[:5] if len(z) in (5, 9) else ""

def norm_address(line1, line2, zipcode):
    words = fold(f"{line1 or ''} {line2 or ''}").replace("#", " # ").split()
    zip5 = norm_zip(zipcode)
    box = re.search(r"\bp ?o ?box (\w+)", " ".join(words))
    if box: return {"house": "pobox" + box.group(1), "street": "pobox", "zip5": zip5}
    kept, i = [], 0
    while i < len(words):
        if words[i] in UNITS and i > 0:    # drop the unit word and its number
            i += 1
            while i < len(words) and words[i] == "#": i += 1
            i += 1
        else:
            kept.append(words[i]); i += 1
    house = kept.pop(0) if kept and re.fullmatch(r"\d+[a-z]?", kept[0]) else ""
    kept = [WORDS.get(w, w) for w in kept]
    if len(kept) > 1 and kept[-1] in DIRECTIONS.values(): kept.pop()
    if len(kept) > 1 and kept[-1] in STREETS.values(): kept.pop()
    if len(kept) > 1 and kept[0] in DIRECTIONS.values(): kept.pop(0)
    return {"house": house, "street": "".join(kept), "zip5": zip5}

def soundex(s):
    s = re.sub(r"[^a-z]", "", s)
    if not s: return ""
    code = {c: d for d, cs in {"1":"bfpv","2":"cgjkqsxz","3":"dt","4":"l","5":"mn","6":"r"}.items() for c in cs}
    out, prev = s[0], code.get(s[0], "")
    for c in s[1:]:
        if c in "hw": continue
        d = code.get(c, "")
        if d and d != prev: out += d
        prev = d
    return (out + "000")[:4]
