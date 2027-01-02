#!/usr/bin/env python3
"""Is the live ÐWallet the released one? Compares every wallet file on the site with the release, byte for byte, and checks that the
wallet's pages load no other program.

    python3 scripts/check-live-wallet.py --tag v0.11.16 [--site https://dogecoin.store]

It sees what a visitor from GitHub gets. A break-in that shows changed files only to chosen people would not be noticed.
"""
import argparse
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OTHERS = ["store/static/js/qrcode-generator.js"]                      # used by the wallet, kept elsewhere
PAGES = {"/wallet/": "app.js", "/wallet/connect": "connect.js", "/wallet/release": "release.js"}

BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"     # asks as a visitor does


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, check=True).stdout


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": BROWSER, "Cache-Control": "no-cache"}), timeout=30) as r:
        return r.read(5_000_000), r.headers, r.url


def problems(site, tag):
    bad = []
    try:
        page, _, at = get(site + "/wallet/")
    except (urllib.error.URLError, OSError) as e:
        return [f"the wallet page can't be read: {e}"]
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(at))        # the wallet may be on its own address
    if urllib.parse.urlsplit(site).scheme == "https" and not base.startswith("https://"):
        return ["the wallet page isn't encrypted"]
    files = git("ls-tree", "-r", "--name-only", tag, "store/static/wallet").decode().split("\n")
    files = [f for f in files if f.endswith((".js", ".css", ".mjs"))]
    if len(files) < 5:
        return ["the release has no wallet files"]
    # The page asks for its files under /static/v/<version>/, so those are the ones to look at.
    versions = set(re.findall(rb"/static/v/([0-9a-f]+)/wallet/", page))
    if len(versions) != 1:
        return ["the wallet page doesn't say which version it uses"]
    folder = f"/static/v/{versions.pop().decode()}/"
    where_is = {f: folder + f.removeprefix("store/static/") for f in files}
    where_is |= {f: f.removeprefix("store") for f in OTHERS}
    where_is |= {"store/static/wallet/sw.js": "/wallet/sw.js"}
    for f, at_ in where_is.items():
        try:
            live = get(base + at_)[0]
        except (urllib.error.URLError, OSError) as e:
            bad.append(f"{f}: can't be read ({e})")
            continue
        if live != git("show", f"{tag}:{f}"):
            bad.append(f"{f}: NOT the released file")
    for path, script in PAGES.items():
        if f"store/static/wallet/{script}" not in files:                       # the live release doesn't have that page yet
            continue
        try:
            html, headers, _ = get(base + path)
        except (urllib.error.URLError, OSError) as e:
            bad.append(f"{path}: can't be read ({e})")
            continue
        html = html.decode("utf-8", "replace")
        for tag_ in re.findall(r"<script\b[^>]*>", html, re.I):
            src = re.search(r"""src=["']([^"']+)""", tag_)
            where = urllib.parse.urlsplit(urllib.parse.urljoin(base + path, src[1])) if src else None
            if not where or f"{where.scheme}://{where.netloc}" != base or where.path not in where_is.values():
                bad.append(f"{path}: loads a program that isn't part of the wallet: {tag_[:120]}")
        if f'src="{folder}wallet/{script}"' not in html:
            bad.append(f"{path}: doesn't load {script}")
        scripts = next((d for d in (headers.get("Content-Security-Policy") or "").split(";") if d.strip().startswith("script-src")), "")
        if not scripts or re.search(r"unsafe|https?:|\*|data:", scripts):
            bad.append(f"{path}: its rules would let other programs run: {scripts.strip() or 'none'}")
    return bad


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tag", required=True)
    p.add_argument("--site", default="https://dogecoin.store")
    p.add_argument("--tries", type=int, default=3, help="a release being installed right now may differ for a few minutes")
    a = p.parse_args()
    if not re.fullmatch(r"[\w.-]+", a.tag) or a.tag.startswith("-"):
        sys.exit("odd release name")
    for n in range(a.tries):
        bad = problems(a.site.rstrip("/"), a.tag)
        if not bad:
            print(f"The live wallet is exactly the one in {a.tag}.")
            return
        if n < a.tries - 1:
            time.sleep(120)
    print(f"The live wallet is NOT the one in {a.tag}:", *bad, "", "If you didn't put another version live by hand just now, treat this as a break-in: close ÐWallet in Admin and look at the server.", sep="\n  ")
    sys.exit(1)


if __name__ == "__main__":
    main()
