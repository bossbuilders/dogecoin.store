# ÐWeb: websites on Dogecoin (first version, switched off)

Our own format, publisher and gateway. No outside service: the gateway reads your own Dogecoin node.

## Publish (ÐWallet → My websites)
Quick page (a few words and a photo), a .zip, or a folder. The wallet checks the files, builds and signs **every** transaction,
then shows the exact price and the address before anything is sent. If it stops half-way it carries on later; the coins it still
needs are kept aside. An update pays only for files that changed. Up to 100 files, 1 MB together, 500 KB each.
Refused: private keys, wallet files, `.env`, server programs, names with spaces. Phone photos are redrawn, which removes where they were taken.

## The format (version 1)
Each file is a Doginal. One last Doginal, `application/json`, lists them; its id is the site:

    {"p":"dweb","v":1,"title":"…","entry":"/index.html","map":{"/index.html":"<id>"},"sha256":{"/index.html":"<hash>"},"prev":"<id of the version before>"}

- 1 to 500 files; every path starts with `/`, up to 256 bytes, no spaces, `? # % \`, `//`, `.` or `..` parts. `map` and `sha256` name the same files.
- `/` opens `entry`. Then: the exact path, `path/index.html` (after adding a `/`), `path.html`, else `/404.html` if there is one.
- One bad entry and it isn't a site. Unknown keys are ignored. Test cases: `tests/vectors/dweb.json`.
- The address is the id's 32 bytes in base32: 52 letters and digits.

`prev` is only what the publisher says. It proves nothing about who owns the older site: that needs names, which come next.

## Gateway (`deploy/gateway/gateway.py`, one file, Python 3.9+)

    python3 gateway.py --conf /path/to/dogecoin.conf --base sites.example --https

- Needs `txindex=1`, a wildcard name `*.sites.example`, its certificate, and a web server in front for HTTPS (pass `X-Real-IP` and the original `Host`).
- **Use a web address of its own, never dogecoin.store**: these are strangers' pages, and one scam could get the whole name blocked.
- `--peer https://other.example` asks another gateway when your node can't answer. It isn't trusted: every transaction must hash to its id, every file to the list.
- Shows a site only once it's in a block (your node decides). "Can't tell now" (503) and "no such site" (404) are never mixed up.
- Sites run in a sandbox: no cookies, storage, forms, frames or outside connections, and nothing of the gateway, the wallet or another site. Links out work.
- `--refuse FILE`: site codes or ids this gateway won't show. It can't remove anything from Dogecoin or from other gateways.
- `/.dweb/health`, `/.dweb/site.json`, `/.dweb/tx/ID` (raw transactions for other gateways, from the own node only).

## Turn on
Admin → settings: `dweb_gateway` (its https address), then `dweb_enabled`. Admins see it before it's open.

## Tests
`tests/app/test_gateway.py`, `tests/js/dweb.test.mjs`, and `python3 tests/e2e/dweb_site.py`: a phone-size browser publishes, the publisher and
first gateway are switched off, and the site opens through another.

## Not yet
Names (Ðomain), "current version" of a name, finding sites, compression, logins and live features. Not tested on the real chain or a real iPhone.
ÐWallet still uses BlockCypher to see coins and send transactions until our own node has caught up (see WALLET.md).
In Dogecoin's usual inscription format, somebody relaying a transaction can alter it before it's confirmed. The rest of the site then stops, and publishing again reuses what's confirmed.

## Names, shops and DogeAI (branch `dweb-names`)

Everything here is off until switched on in Admin → Settings: `names_enabled`, `dweb_enabled`, `site_ai_enabled`.

**Names.** `.doge` and `.dogecoin`, by the open rules people have used since 2023 (github.com/jonheaven/dns), read by our own ÐAWG
0.5 (branch `dawg-names`). ÐAWG must have read every block from the first Doginal in a data folder begun with 0.5. Getting a name is two
transactions: the first fixes every byte and hides the name; the second goes out one block later. A name already taken anywhere is
never offered. When no indexer is sure, the wallet says so and does nothing. Emoji and other alphabets are different names and aren't handled.

**Gateway.** `--names http://127.0.0.1:8090` opens `maria.doge.BASE` (needs wildcard certificates for `*.doge.BASE` and
`*.dogecoin.BASE`) and `BASE/s/maria.doge/`. `/.dweb/pay?amount=5` is what a name's code opens. `--wallet` adds the ÐWallet button.
`--orders FOLDER` takes orders and passes copies to each `--peer`; they're deleted after 60 days, or when the owner is done.

**Shop.** `shop.json` in the site: `{"p":"dweb-shop","v":1,"name","items":[{"id","name","price",…}],"ship","deliver","pay","key","box"}`.
Orders are locked with a P-256 key made from the owner's spending key (ECDH, HKDF-SHA256, AES-256-GCM). `box` is the hash of a second secret; showing the
secret collects the orders. The customer pays `pay` directly; the last five decimals of the amount tell orders apart. The wallet recomputes each
order's price from its own copy of the shop. Known limits: no stock counting, DOGE prices only, a visitor trusts the gateway they
open the shop through (a dishonest one could show a changed page), refunds are done by hand.

**DogeAI.** `store/sitemaker.py` fills in the form with one tool call and publishes nothing. Prices, links, email addresses and phone numbers
the owner didn't write are taken out again. The words go to the AI provider DogeAI uses; photos don't.

Tests: `tests/e2e/names_shop.py PATH_TO_dawg`, `tests/app/test_{names,orders,sitemaker}.py`, `tests/js/{names,shop}.test.mjs`.
