"""Keys, signatures, sealed packages and signed web calls.

Every package is locked so that only its reader can open it, and signed so the
reader can tell who made it.
"""
import hashlib, json, os, secrets, struct, time
from pathlib import Path
import requests
from nacl import bindings as nb
from nacl.exceptions import CryptoError

ROLES = ("hub", "company", "exchange")


class WireError(Exception):
    """A message failed a check. It must not be used."""


class Unreachable(WireError):
    """The hub did not answer."""


# ---------- keys ----------

def new_identity(role):
    sign_public, sign_secret = nb.crypto_sign_keypair()
    box_public, box_secret = nb.crypto_box_keypair()
    private = {"role": role, "sign_secret": sign_secret.hex(), "box_secret": box_secret.hex(),
               "sign": sign_public.hex(), "box": box_public.hex()}
    return private, {"sign": sign_public.hex(), "box": box_public.hex()}


def new_network(hub_url):
    """Keys for every role: ({role: private}, the public network.json)."""
    privates, network = {}, {}
    for role in ROLES:
        privates[role], network[role] = new_identity(role)
    network["hub"]["url"] = hub_url
    return privates, network


def fingerprint(public):
    d = hashlib.sha256(bytes.fromhex(public["sign"]) + bytes.fromhex(public["box"])).hexdigest()[:32]
    return " ".join(d[i:i + 4] for i in range(0, 32, 4))


def load_identity(role, folder="secrets"):
    path = Path(folder) / f"{role}.json"
    if not path.exists():
        raise SystemExit(f"Missing {path}. Copy it here from the machine where you ran setup.")
    return json.loads(path.read_text())


def load_network(path="network.json"):
    path = os.environ.get("EMPMATCH_NETWORK", path)
    if not Path(path).exists():
        raise SystemExit(f"Missing {path}. Run setup first, or copy it from the machine where you did.")
    return json.loads(Path(path).read_text())


# ---------- signed JSON ----------

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _sign(secret_hex, message):
    return nb.crypto_sign(message, bytes.fromhex(secret_hex))[:64].hex()


def _check(public_hex, message, signature_hex):
    try:
        nb.crypto_sign_open(bytes.fromhex(signature_hex) + message, bytes.fromhex(public_hex))
    except (CryptoError, ValueError, TypeError):
        raise WireError("BAD_SIGNATURE")


def sign_json(identity, label, obj):
    obj = {k: v for k, v in obj.items() if k != "signature"}
    return {**obj, "signature": _sign(identity["sign_secret"], f"empmatch/{label}/v1\n".encode() + canonical(obj))}


def check_json(public, label, obj):
    if not isinstance(obj, dict) or "signature" not in obj:
        raise WireError("BAD_SIGNATURE")
    body = {k: v for k, v in obj.items() if k != "signature"}
    _check(public["sign"], f"empmatch/{label}/v1\n".encode() + canonical(body), obj["signature"])
    return body


# ---------- sealed packages ----------

def number_nonce(i):
    return struct.pack("<Q", i) + bytes(4)


def lock(key, i, extra, data):
    return nb.crypto_aead_chacha20poly1305_ietf_encrypt(data, extra, number_nonce(i), key)


def unlock(key, i, extra, data):
    try:
        return nb.crypto_aead_chacha20poly1305_ietf_decrypt(data, extra, number_nonce(i), key)
    except CryptoError:
        raise WireError("CANNOT_OPEN")


def open_sealed(secret_hex, sealed_hex):
    secret = bytes.fromhex(secret_hex)
    try:
        return nb.crypto_box_seal_open(bytes.fromhex(sealed_hex), nb.crypto_scalarmult_base(secret), secret)
    except CryptoError:
        raise WireError("CANNOT_OPEN")


def seal_to(public_hex, data):
    return nb.crypto_box_seal(data, bytes.fromhex(public_hex)).hex()


def make_package(identity, run_id, kind, reader, reader_box, row_bytes, data, notes=None):
    if len(data) % row_bytes:
        raise ValueError("data is not a whole number of rows")
    key = secrets.token_bytes(32)
    body = lock(key, 0, bytes.fromhex(run_id) + kind.encode(), data)
    header = sign_json(identity, "manifest", {
        "run_id": run_id, "kind": kind, "sender": identity["role"], "reader": reader,
        "row_bytes": row_bytes, "count": len(data) // row_bytes, "notes": notes or {},
        "sealed_key": seal_to(reader_box, key), "sha256": hashlib.sha256(body).hexdigest()})
    head = json.dumps(header).encode()
    return struct.pack("<I", len(head)) + head + body


def read_header(network, blob):
    """Checks who made a package and that it arrived unchanged. Does not open it."""
    try:
        size = struct.unpack("<I", blob[:4])[0]
        header = json.loads(blob[4:4 + size])
        body = blob[4 + size:]
        header = check_json(network[header["sender"]], "manifest", header)
        if hashlib.sha256(body).hexdigest() != header["sha256"]:
            raise WireError("BAD_MANIFEST")
        if len(body) != header["count"] * header["row_bytes"] + 16:
            raise WireError("BAD_MANIFEST")
    except (struct.error, KeyError, ValueError, TypeError):
        raise WireError("BAD_MANIFEST")
    return header, body


def open_package(network, blob, run_id, kind, sender, reader, box_secret):
    header, body = read_header(network, blob)
    if (header["run_id"], header["kind"], header["sender"], header["reader"]) != (run_id, kind, sender, reader):
        raise WireError("BAD_MANIFEST")
    key = open_sealed(box_secret, header["sealed_key"])
    return header, unlock(key, 0, bytes.fromhex(run_id) + kind.encode(), body)


def rows(data, n):
    return [data[i:i + n] for i in range(0, len(data), n)]


# ---------- signed web calls ----------

def call_text(method, path, body, when, nonce):
    return "\n".join(["empmatch/http/v1", method, path, hashlib.sha256(body).hexdigest(), when, nonce]).encode()


class Api:
    """Talks to the hub. Every call is signed with the caller's key."""

    def __init__(self, identity, network):
        self.identity = identity
        self.url = network["hub"]["url"].rstrip("/")
        self.web = requests.Session()

    def call(self, method, path, body=b"", timeout=600):
        for attempt in range(6):
            when, nonce = str(int(time.time())), secrets.token_hex(16)
            headers = {"X-Party": self.identity["role"], "X-Time": when, "X-Nonce": nonce,
                       "X-Signature": _sign(self.identity["sign_secret"], call_text(method, path, body, when, nonce)),
                       "Content-Type": "application/octet-stream"}
            try:
                r = self.web.request(method, self.url + path, data=body, headers=headers, timeout=timeout)
            except (requests.ConnectionError, requests.Timeout):
                if attempt == 5:
                    raise Unreachable(f"Cannot reach the hub at {self.url}. Is it running, and is its port open?")
                time.sleep(min(2 ** attempt, 10))
                continue
            return r

    def json(self, method, path, obj=None, timeout=600):
        r = self.call(method, path, json.dumps(obj).encode() if obj is not None else b"", timeout)
        if r.status_code >= 400:
            try: code = r.json().get("detail", r.text)
            except ValueError: code = r.text[:200]
            raise WireError(f"The hub refused {method} {path}: {code}")
        return r.json()

    def put(self, run_id, kind, blob):
        r = self.call("PUT", f"/runs/{run_id}/{kind}", blob)
        if r.status_code >= 400:
            raise WireError(f"The hub refused package {kind}: {r.text[:200]}")

    def get(self, run_id, kind):
        """The package, or None if it is not there yet."""
        r = self.call("GET", f"/runs/{run_id}/{kind}")
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise WireError(f"The hub refused to send {kind}: {r.text[:200]}")
        return r.content
