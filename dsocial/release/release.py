#!/usr/bin/env python3
"""Makes, signs and checks releases of the ÐSocial app. One file, Python 3.8 or newer, nothing to install.

On any computer, in the code:
  release.py pack --signers signers.json --out dsocial.json      # an unsigned release of the last commit
  release.py add dsocial.json --answer "..."                     # puts in the signature ÐWallet gave (at /wallet/release)
  release.py check dsocial.json --root FINGERPRINT [--source]    # who signed it; --source compares it with the public code

On a computer that is never online (copy this one file to it):
  release.py key --out NAME.dsocial-key                          # makes a signing key, locked with a passphrase
  release.py signers --key PUBLIC --key PUBLIC --need 2 --out signers.json      # who may sign (--after: change them)
  release.py sign FILE --key NAME.dsocial-key                    # signs a release, or a list of signers

The whole routine is in docs/SOCIAL_RELEASES.md.
"""
import argparse
import base64
import binascii
import getpass
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys

# --- ed25519 (identical in store/ed25519.py and deploy/node/dnode.py; a test compares them) ---
import hashlib as _hl

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _ed_add(a, b):
    e, f = (a[1] - a[0]) * (b[1] - b[0]) % _P, (a[1] + a[0]) * (b[1] + b[0]) % _P
    c, d = 2 * a[3] * b[3] * _D % _P, 2 * a[2] * b[2] % _P
    x, y, z, t = f - e, d - c, d + c, f + e
    return x * y % _P, z * t % _P, y * z % _P, x * t % _P


def _ed_mul(s, p):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _ed_add(q, p)
        p = _ed_add(p, p)
        s >>= 1
    return q


def _ed_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _I % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sign else x


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _ed_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _ed_pack(p):
    zi = pow(p[2], _P - 2, _P)
    x, y = p[0] * zi % _P, p[1] * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _ed_unpack(b):
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _ed_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _ed_secret(seed):
    h = _hl.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    return (a & ((1 << 254) - 8)) | (1 << 254), h[32:]


def ed_public(seed):
    return _ed_pack(_ed_mul(_ed_secret(seed)[0], _G))


def ed_sign(seed, msg):
    a, prefix = _ed_secret(seed)
    pub = _ed_pack(_ed_mul(a, _G))
    r = int.from_bytes(_hl.sha512(prefix + msg).digest(), "little") % _L
    rs = _ed_pack(_ed_mul(r, _G))
    h = int.from_bytes(_hl.sha512(rs + pub + msg).digest(), "little") % _L
    return rs + ((r + h * a) % _L).to_bytes(32, "little")


def ed_verify(pub, msg, sig):
    if len(pub) != 32 or len(sig) != 64:
        return False
    a, r, s = _ed_unpack(pub), _ed_unpack(sig[:32]), int.from_bytes(sig[32:], "little")
    if a is None or r is None or s >= _L:
        return False
    if _ed_pack(_ed_mul(8, a)) == _ed_pack((0, 1, 1, 0)):
        return False                                   # a small-order key would accept signatures nobody made
    h = int.from_bytes(_hl.sha512(sig[:32] + pub + msg).digest(), "little") % _L
    x, y = _ed_mul(s, _G), _ed_add(r, _ed_mul(h, a))
    return (x[0] * y[2] - y[0] * x[2]) % _P == 0 and (x[1] * y[2] - y[1] * x[2]) % _P == 0
# --- end ed25519 ---


# --- app release (identical in dsocial/release/release.py and deploy/node/dnode.py; a test compares them) ---
RELEASE_MAX = 8 * 1024 * 1024
RELAY_RE = re.compile(r"wss://[a-z0-9.-]+(:\d{1,5})?/[A-Za-z0-9/_-]*|ws://127\.0\.0\.1:\d{1,5}/[A-Za-z0-9/_-]*")
SITE_RE = re.compile(r"https://[a-z0-9.-]+(:\d{1,5})?|http://127\.0\.0\.1:\d{1,5}")


def text_print(text):
    return hashlib.sha256(text.encode()).hexdigest()


_SP, _SN = 2 ** 256 - 2 ** 32 - 977, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_SG = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798, 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _sec_add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % _SP == 0:
            return None
        m = 3 * a[0] * a[0] * pow(2 * a[1], _SP - 2, _SP) % _SP
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], _SP - 2, _SP) % _SP
    x = (m * m - a[0] - b[0]) % _SP
    return x, (m * (a[0] - x) - a[1]) % _SP


def _sec_mul(k, p):
    q = None
    while k:
        if k & 1:
            q = _sec_add(q, p)
        p, k = _sec_add(p, p), k >> 1
    return q


def wallet_verify(pub, msg, sig):
    """A signed Dogecoin message (65 bytes), checked against a wallet's compressed public key."""
    if len(pub) != 33 or pub[0] not in (2, 3) or len(sig) != 65:
        return False
    x, r, s = int.from_bytes(pub[1:], "big"), int.from_bytes(sig[1:33], "big"), int.from_bytes(sig[33:], "big")
    y = pow(x * x * x + 7, (_SP + 1) // 4, _SP)
    if x >= _SP or (y * y - x * x * x - 7) % _SP or not 0 < r < _SN or not 0 < s < _SN:
        return False
    y = y if y & 1 == pub[0] & 1 else _SP - y
    n = len(msg)
    size = bytes([n]) if n < 253 else b"\xfd" + n.to_bytes(2, "little") if n < 65536 else b"\xfe" + n.to_bytes(4, "little")
    z = int.from_bytes(hashlib.sha256(hashlib.sha256(b"\x19Dogecoin Signed Message:\n" + size + msg).digest()).digest(), "big")
    w = pow(s, _SN - 2, _SN)
    at = _sec_add(_sec_mul(z * w % _SN, _SG), _sec_mul(r * w % _SN, (x, y)))
    return at is not None and at[0] % _SN == r


def good_sig(key, label, text, sig):
    """key: 64 characters for a key file's key, 66 for the release key ÐWallet makes."""
    return (ed_verify if len(key) == 64 else wallet_verify)(bytes.fromhex(key), f"{label}\n{text}".encode(), base64.b64decode(sig))


def signed_by(who, label, text, sigs):
    """Did enough of these signers sign this very text?"""
    return sum(k in sigs and good_sig(k, label, text, sigs[k]) for k in who["keys"]) >= who["need"]


def read_signers(text):
    """Who may sign: {"v":1,"n":1,"need":2,"keys":[...]}. n counts the changes."""
    d = json.loads(text)
    keys = d["keys"]
    if d["v"] != 1 or type(d["n"]) is not int or d["n"] < 1 or not 0 < len(keys) <= 10 or len(set(keys)) != len(keys) \
            or not all(re.fullmatch(r"[0-9a-f]{64}|0[23][0-9a-f]{64}", k) for k in keys) or type(d["need"]) is not int or not 1 <= d["need"] <= len(keys):
        raise ValueError("bad list of signers")
    return d


def version_tuple(v):
    if not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v):
        raise ValueError("bad version")
    return tuple(int(x) for x in v.split("."))


def read_release(raw, root=None, pin=None, have=None):
    """Opens a release file only when the right people signed it. Raises ValueError with the reason.

    root: the fingerprint of the first list of signers, the one thing a person checks by hand. Used when there is no pin.
    pin: the text of the list believed until now. A newer list counts only when the one before it signed it, and it signed itself.
    have: {"version", "print"} of the release already in use. Nothing older is taken, nor another one with the same number.
    """
    try:
        if len(raw) > RELEASE_MAX:
            raise ValueError("the file is too big")
        box = json.loads(raw)
        now = read_signers(pin) if pin else None
        for s in box["signers"]:
            d = read_signers(s["text"])
            if now is None:
                if d["n"] != 1 or not root or text_print(s["text"]) != root:
                    raise ValueError("it comes from other signers than the ones you chose")
            elif d["n"] <= now["n"]:
                continue
            elif d["n"] != now["n"] + 1 or not signed_by(now, "DSOCIAL-SIGNERS:v1", s["text"], s["sigs"]):
                raise ValueError("the signers changed without the old ones agreeing")
            if not signed_by(d, "DSOCIAL-SIGNERS:v1", s["text"], s["sigs"]):
                raise ValueError("the signers haven't all shown that they hold their keys")
            pin, now = s["text"], d
        if now is None or not signed_by(now, "DSOCIAL-RELEASE:v1", box["release"], box["sigs"]):
            raise ValueError("it isn't signed by enough of the signers")
        m, mark = json.loads(box["release"]), text_print(box["release"])
        if m["v"] != 1 or m["app"] != "dsocial":
            raise ValueError("it isn't a release of this app")
        if have and version_tuple(m["version"]) < version_tuple(have["version"]):
            raise ValueError(f"it is older ({m['version']}) than the one you have ({have['version']})")
        if have and m["version"] == have["version"] and mark != have["print"]:
            raise ValueError(f"it is a different {m['version']} than the one you have")
        version_tuple(m["version"])
        files = {k: base64.b64decode(v, validate=True) for k, v in box["files"].items()}
        if {k: hashlib.sha256(v).hexdigest() for k, v in files.items()} != m["files"] or "index.html" not in files:
            raise ValueError("its files aren't the ones that were signed")
        c = m["config"]
        if not all(RELAY_RE.fullmatch(u) for u in c["relays"]) or not SITE_RE.fullmatch(c["og"]) or not SITE_RE.fullmatch(c["dw"]):
            raise ValueError("bad settings")
    except (KeyError, TypeError, AttributeError, RecursionError, UnicodeError, json.JSONDecodeError, binascii.Error) as e:
        raise ValueError("it isn't a release file, or it is damaged") from e
    return {"version": m["version"], "print": mark, "source": m["source"], "config": c, "files": files, "pin": pin}
# --- end app release ---


# What goes into a release: folder in the release, where it comes from, and which files. New app files join by themselves.
PARTS = [("app/", "dsocial/app/", r"[a-z0-9_-]+\.(mjs|css)"), ("client/", "dsocial/client/", r"[a-z0-9_-]+\.mjs"), ("rules/", "dsocial/rules/", r"rules\.mjs"),
         ("core/", "store/static/wallet/", r"(core|social)\.js"), ("core/vendor/", "store/static/wallet/vendor/", r"(noble-secp256k1\.esm|ripemd160)\.js"),
         ("css/", "store/static/css/", r"social-fonts\.css"), ("fonts/", "store/static/fonts/", r"(cardo-regular|cardo-bold|dmsans)\.woff"),
         ("", "dsocial/release/", r"(index\.html|node\.css)")]
LOCK_ROUNDS = 1_000_000


def stop(why):
    sys.exit(f"{why}")


def dump(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def groups(h):
    return " ".join(h[i:i + 4] for i in range(0, len(h), 4)).upper()


def read(path):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read(RELEASE_MAX + 1))
    except (OSError, ValueError) as e:
        stop(f"Couldn't read {path}: {e}")


def write(path, text, new=True, mode=0o644):
    """A new file, or the same one replaced in a single step."""
    try:
        with os.fdopen(os.open(path if new else path + ".new", os.O_WRONLY | os.O_CREAT | (os.O_EXCL if new else os.O_TRUNC), mode), "w") as f:
            f.write(text)
        if not new:
            os.replace(path + ".new", path)
    except FileExistsError:
        stop(f"{path} already exists. Nothing was changed.")


# ---------- keys ----------
def lock(passphrase, salt, rounds):
    return hashlib.pbkdf2_hmac("sha512", passphrase.encode(), salt, rounds, 32)


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def cmd_key(a):
    at = os.path.abspath(a.out)
    while at != os.path.dirname(at):
        at = os.path.dirname(at)
        if os.path.exists(os.path.join(at, ".git")):
            stop("That folder holds code that gets shared. Keep the key on a USB stick instead.")
    if os.path.exists(a.out):
        stop(f"{a.out} already exists. Nothing was changed.")
    one = getpass.getpass("Choose a passphrase (16 characters or more, for example five random words): ")
    if len(one) < 16:
        stop("That passphrase is too short. Nothing was made.")
    if getpass.getpass("The same again: ") != one:
        stop("Those two weren't the same. Nothing was made.")
    seed, salt = secrets.token_bytes(32), secrets.token_bytes(32)
    pub = ed_public(seed).hex()
    # The salt is never used twice, so the locking key is used for this one seed only.
    write(a.out, dump({"dsocial_key": 1, "public": pub, "salt": salt.hex(), "rounds": LOCK_ROUNDS, "locked": xor(seed, lock(one, salt, LOCK_ROUNDS)).hex()}) + "\n", mode=0o600)
    if open_key(a.out, one) != seed:
        stop("The key file didn't read back correctly. Delete it and use another stick.")
    print(f"\nMade {a.out}. Keep it, and keep the passphrase on paper somewhere else. Neither can be restored by anyone.\n\nPublic key (this one is for sharing):\n{pub}")


def open_key(path, passphrase):
    k = read(path)
    try:
        seed = xor(bytes.fromhex(k["locked"]), lock(passphrase, bytes.fromhex(k["salt"]), k["rounds"]))
        good = k["dsocial_key"] == 1 and len(seed) == 32 and ed_public(seed).hex() == k["public"]
    except (KeyError, TypeError, ValueError):
        stop(f"{path} isn't a key file, or it is damaged.")
    return seed if good else stop("Wrong passphrase, or the key file is damaged.")


# ---------- who may sign ----------
def cmd_signers(a):
    before = read(a.after)["signers"] if a.after else []
    text = dump({"v": 1, "n": read_signers(before[-1]["text"])["n"] + 1 if before else 1, "need": a.need, "keys": sorted(k.strip().lower() for k in a.key)})
    try:
        read_signers(text)
    except ValueError:
        stop("Give 1 to 10 different public keys of 64 characters (a key file) or 66 (ÐWallet), and --need between 1 and that number.")
    write(a.out, dump({"signers": before + [{"text": text, "sigs": {}}]}) + "\n")
    print(f"Made {a.out}: {a.need} of {len(a.key)} must sign each release. Now every one of them signs this file"
          + (", and so do enough of the signers before them." if before else ".") + f"\nFingerprint of the first list:\n{groups(text_print((before or [{'text': text}])[0]['text']))}")


# ---------- releases ----------
def git(*args):
    p = subprocess.run(["git", "-C", os.path.dirname(os.path.abspath(__file__)), *args], capture_output=True)
    return p.stdout if p.returncode == 0 else stop("git: " + p.stderr.decode("utf-8", "replace").strip())


def build(ref):
    """The release's text and files, read from one commit and nothing else, so everyone gets the same."""
    top = git("rev-parse", "--show-toplevel").decode().strip()
    source = git("rev-parse", "--verify", ref + "^{commit}").decode().strip()
    files = {}
    for to, folder, names in PARTS:
        for path in git("-C", top, "ls-tree", "--name-only", source, folder).decode().split("\n"):
            name = path[len(folder):]
            if re.fullmatch(names, name):
                files[to + name] = git("-C", top, "cat-file", "blob", f"{source}:{path}")
    s = json.loads(git("-C", top, "cat-file", "blob", f"{source}:dsocial/release/settings.json"))
    m = {"v": 1, "app": "dsocial", "version": s.pop("version"), "source": source, "config": s, "files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}}
    return dump(m), files


def cmd_pack(a):
    text, files = build(a.commit)
    m = json.loads(text)
    if a.out:
        write(a.out, dump({"release": text, "sigs": {}, "signers": read(a.signers)["signers"] if a.signers else [], "files": {k: base64.b64encode(v).decode() for k, v in files.items()}}) + "\n")
    print(f"ÐSocial {m['version']} from commit {m['source']}, {len(files)} files. Not signed.\nFingerprint: {groups(text_print(text))}")


def cmd_sign(a):
    box = read(a.file)
    release = "release" in box
    if release:
        m = json.loads(box["release"])
        if {k: hashlib.sha256(base64.b64decode(v)).hexdigest() for k, v in box["files"].items()} != m["files"]:
            stop("The files inside aren't the ones it lists. Don't sign this.")
        label, text, sigs, who = "DSOCIAL-RELEASE:v1", box["release"], box["sigs"], read_signers(box["signers"][-1]["text"]) if box["signers"] else stop("This release doesn't say who may sign. Pack it again with --signers.")
        print(f"You are about to sign ÐSocial {m['version']}, {len(m['files'])} files, from commit\n  {m['source']}\n"
              "Everyone who runs the signed app will get exactly this code.\n")
        typed = input("Type the first 16 characters of the fingerprint that GitHub shows for this release: ")
        if re.sub(r"\s", "", typed).lower() != text_print(text)[:16]:
            stop("That isn't this release's fingerprint. Nothing was signed. Don't sign until you know why.")
    else:
        last = box["signers"][-1]
        label, text, sigs, who = "DSOCIAL-SIGNERS:v1", last["text"], last["sigs"], read_signers(last["text"])
        print(f"You are about to sign who may release ÐSocial: {who['need']} of these {len(who['keys'])} keys.\n  " + "\n  ".join(who["keys"]))
        if input("Are these the right keys? (yes/no) ").strip().lower() != "yes":
            stop("Nothing was signed.")
    seed = open_key(a.key, getpass.getpass("Passphrase: "))
    pub = ed_public(seed).hex()
    old = [] if release or len(box["signers"]) < 2 else read_signers(box["signers"][-2]["text"])["keys"]
    if pub not in who["keys"] + old:
        stop("This key isn't one of the signers. Nothing was signed.")
    sigs[pub] = base64.b64encode(ed_sign(seed, f"{label}\n{text}".encode())).decode()
    write(a.file, dump(box) + "\n", new=False)
    have = sum(k in sigs for k in who["keys"])
    if old:
        print(f"Signatures from the signers before: {sum(k in sigs for k in old)} of the {read_signers(box['signers'][-2]['text'])['need']} it needs.")
    print(f"Signed. It has {have} of the {who['need']} signatures it needs." if have < who["need"] else f"Signed. It has the {who['need']} signatures it needs.")


def cmd_add(a):
    box = read(a.file)
    last = box["signers"][-1] if box["signers"] else stop("This file doesn't say who may sign.")
    label, text, sigs = ("DSOCIAL-RELEASE:v1", box["release"], box["sigs"]) if "release" in box else ("DSOCIAL-SIGNERS:v1", last["text"], last["sigs"])
    who = read_signers(last["text"])
    before = read_signers(box["signers"][-2]["text"])["keys"] if "release" not in box and len(box["signers"]) > 1 else []
    try:
        answer = json.loads(a.answer)
        key, sig = answer["key"], answer["sig"]
        good = key in who["keys"] + before and good_sig(key, label, text, sig)
    except (ValueError, KeyError, TypeError):
        good = False
    if not good:
        stop("That signature isn't for this file, or isn't from one of its signers. Nothing was changed.")
    sigs[key] = sig
    write(a.file, dump(box) + "\n", new=False)
    print(f"Added. It has {sum(k in sigs for k in who['keys'])} of the {who['need']} signatures it needs.")


def cmd_check(a):
    with open(a.file, "rb") as f:
        raw = f.read(RELEASE_MAX + 1)
    try:
        r = read_release(raw, root=re.sub(r"[\s-]", "", a.root).lower())
    except ValueError as e:
        stop(f"NOT GENUINE: {e}.")
    print(f"Genuine: ÐSocial {r['version']} from commit {r['source']}.\nFingerprint: {groups(r['print'])}")
    if a.source:
        if not re.fullmatch(r"[0-9a-f]{40}", r["source"]):
            stop("It doesn't name a commit.")
        text, files = build(r["source"])
        if text_print(text) != r["print"]:
            stop("NOT THE PUBLIC CODE: these differ: " + (", ".join(sorted(k for k in {*files, *r["files"]} if files.get(k) != r["files"].get(k))) or "its settings"))
        print("It is exactly the public code of that commit.")


def main():
    ap = argparse.ArgumentParser(description="ÐSocial releases")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("key"); p.add_argument("--out", required=True)
    p = sub.add_parser("signers"); p.add_argument("--key", action="append", required=True); p.add_argument("--need", type=int, required=True)
    p.add_argument("--after", help="the signers.json in use now, when changing who may sign"); p.add_argument("--out", required=True)
    p = sub.add_parser("pack"); p.add_argument("--commit", default="HEAD"); p.add_argument("--signers"); p.add_argument("--out")
    p = sub.add_parser("sign"); p.add_argument("file"); p.add_argument("--key", required=True)
    p = sub.add_parser("add"); p.add_argument("file"); p.add_argument("--answer", required=True)
    p = sub.add_parser("check"); p.add_argument("file"); p.add_argument("--root", required=True); p.add_argument("--source", action="store_true")
    a = ap.parse_args()
    {"key": cmd_key, "signers": cmd_signers, "pack": cmd_pack, "sign": cmd_sign, "add": cmd_add, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
