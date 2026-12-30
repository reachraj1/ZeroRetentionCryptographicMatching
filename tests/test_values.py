"""Fixed values from the build specs. If one of these changes, the two sides stop matching."""
import hashlib, rbcl
from empmatch import curve, normalize as n
from empmatch.clues import make_clues
from empmatch.pairs_io import answer_row
from empmatch.people import NICKNAMES
from empmatch.sketch import sketch, tag

RUN = bytes(range(16))
def test_key(word): return rbcl.crypto_core_ristretto255_scalar_reduce(hashlib.sha512(word).digest())
test_key.__test__ = False
A, B, K = test_key(b"test-a"), test_key(b"test-b"), test_key(b"test-k")


def person(first, last, phone, line1, zipcode):
    return n.norm_name(first, last, NICKNAMES), [n.norm_phone(phone)], [n.norm_address(line1, "", zipcode)]


JON = person("Jon", "Smith", "(703) 555-0142", "123 North Main Street, Apt 4B", "22101-1234")
JOHN = person("John", "Smith", "+1 703.555.0142", "123 N Main St #4B", "22101")


def test_normalization():
    assert n.norm_phone("1-703-555-0142 ext 12") == "+17035550142"
    assert n.norm_phone("+44 20 7946 0958") == "+442079460958"
    assert n.norm_phone("555-0142") is None and n.norm_phone("703-055-0142") is None
    assert (n.norm_zip("7030"), n.norm_zip("22101-1234")) == ("07030", "22101")
    assert n.norm_name("Dr. José", "O'Brien-Núñez Jr.", NICKNAMES) == {"first": "jose", "last": "obriennunez"}
    assert n.norm_name("Bill", "Van der Berg", NICKNAMES) == {"first": "william", "last": "vanderberg"}
    assert n.norm_address("88 Oak Ridge Rd", "", "22102") == n.norm_address("88 Oakridge Road", "", "22102")
    assert n.norm_address("P.O. Box 77", "", "22102")["house"] == "pobox77"
    assert n.norm_address("45 Fifth Avenue", "", "10003")["street"] == "5th"
    assert n.norm_address("9 St James Place", "#3", "7030") == {"house": "9", "street": "stjames", "zip5": "07030"}
    assert [n.soundex(x) for x in ("smith", "ashcraft", "pfister", "vanderberg")] == ["s530", "a261", "p236", "v536"]


def test_jon_and_john_give_the_same_clues():
    for kinds, count in (({1, 2, 3, 4, 5, 6}, 22), ({3, 5, 6, 7}, 20)):
        clues = make_clues(*JON, kinds)
        assert len(clues) == count and clues == make_clues(*JOHN, kinds)


def test_scrambling_values():
    clue = next(c for c, k in make_clues(*JON, {1}, typo=False).items())
    point = curve.to_point(RUN, clue)
    assert point.hex() == "8e5693fc21fab8797b41391f360777d8e749ff913da1e57335a11d891e07cc62"
    assert curve.scramble(B, curve.scramble(A, point)) == curve.scramble(A, curve.scramble(B, point))
    assert curve.scramble(B, curve.scramble(A, point)).hex() == \
        "483b5ae94185644cac90d15cf8a3f9e525cd0a0ccd2f09986aa961eb7bdc8d11"


def test_clue_code_values():
    clue = next(c for c, k in make_clues(*JON, {7}, typo=False).items())
    finished = curve.unscramble(A, curve.scramble(K, curve.scramble(A, curve.to_point(RUN, clue))))
    assert finished == curve.scramble(K, curve.to_point(RUN, clue))
    assert curve.clue_code(RUN, finished).hex() == "9dfcf345c4af90ae7412e26719d046f1"


def test_similarity_values():
    assert f"{sketch('first', 'john'):032x}" == "97130e3fe7875aae78635645c6a61e6e"
    assert tag("phone", "+17035550142", 40) == 0x16db390181
    differ = lambda f, a, b: bin(sketch(f, a) ^ sketch(f, b)).count("1")
    assert differ("first", "michael", "micheal") == 39 and differ("first", "john", "mary") == 67


def test_half_answers_only_work_together():
    pad, e, u = b"\x01" * 32, bytes(range(1, 9)), bytes(range(17, 25))
    one, two = answer_row(pad, 5, 1, 0, e, u), answer_row(pad, 5, 0, 1, e, u)
    assert one.hex() == "555ce776efca765b3dc61a12dc3908226c"
    assert bytes(a ^ b for a, b in zip(one, two)).hex() == "0301020304050607081112131415161718"
