# Signed ÐSocial releases, and the copy on your own ÐNode

A website sends its code again at every visit, so whoever controls the web server can change it. A ÐNode's copy doesn't come
from the website: it is a release that the signers signed on an offline computer, and the ÐNode opens nothing else.

**State:** built and tested on one computer. No signing key has been made yet, so there is no release and nothing to open.

| Part | Where |
| --- | --- |
| Making, signing and checking | `dsocial/release/release.py` (one file, Python 3.8+, nothing to install) |
| What the app starts with: version, relays, wallets | `dsocial/release/settings.json` |
| The signed release, once there is one | `dsocial/release/dsocial-app.json`, also at `/network/dsocial-app.json` |
| The ÐNode's side | `app` in `deploy/node/dnode.py` |
| Tests | `tests/app/test_social_release.py`, `tests/e2e/dsocial_node.mjs` |

## For ÐNode owners

```
python3 ~/.dnode/dnode.py app --on --signers <fingerprint> --relay wss://… --relay wss://…
```
Then open `http://127.0.0.1:5091` on that computer. Compare the signers' fingerprint with one you got another way, not only from the website:
it is the one thing you have to trust. After that:

- A release counts only with enough signatures. An older one, or a second one with the same number, is refused.
- It looks for a newer release every day, in the store and on GitHub (`--auto no` stops that, `--update` looks now, `--file` takes one from a USB stick).
- If the file on the computer is changed, the page closes.
- Only that computer's own browser can open it. Phones can't, because browsers don't allow encryption on an address without a certificate.
- Your wallet approves it once, as its own device. It may ask the wallets about devices and nothing else.

## Setting up the signing keys (once)

Recommended: three keys on three USB sticks, and two of them needed for each release. One stolen stick can't sign, and one lost
stick doesn't stop you. Two people can each hold one. With only one key, its thief can sign and its loss ends updates.

You need a computer that stays offline, with Python 3. Never make or use a key on the web server or in a cloud session.

1. Copy `dsocial/release/release.py` to a stick and take it to the offline computer.
2. For each key, with its own stick and its own passphrase:
   `python3 release.py key --out /path/to/stick/one.dsocial-key`. Write the passphrase on paper and keep it away from the stick. Copy the public key.
3. `python3 release.py signers --key PUBLIC1 --key PUBLIC2 --key PUBLIC3 --need 2 --out signers.json`
4. Every key signs that list: `python3 release.py sign signers.json --key /path/to/stick/one.dsocial-key`, and the same for the others.
5. Bring back **only `signers.json`**. It holds nothing secret. Its fingerprint goes into `APP_ROOT` in `deploy/node/dnode.py`, and should also be
   published in places with separate passwords, so people can compare.

## Making a release

1. Raise `version` in `dsocial/release/settings.json` and merge. GitHub's "ÐSocial rules" run on `main` builds the release itself and shows its fingerprint.
2. At that same commit: `python3 dsocial/release/release.py pack --signers signers.json --out dsocial-app.json`.
3. Take the file to the offline computer. Each signer runs `python3 release.py sign dsocial-app.json --key …` and types the fingerprint
   **as GitHub shows it**. A file that was swapped on the way is refused.
4. Check it, then put it at `dsocial/release/dsocial-app.json` and merge:
   `python3 dsocial/release/release.py check dsocial-app.json --root <fingerprint of the signers> --source`

Anyone can run that last line. With `--source` it builds the release again from the public code and says if it differs.

## Lost or stolen keys

- **Changing the signers:** `release.py signers --after signers.json --key … --need … --out new.json`. Enough of the old signers sign it, and enough
  of the new ones. The next release is packed with `new.json`. ÐNodes follow by themselves, also if they missed a release.
- **Too many lost:** no update can be signed. Each owner has to start over by hand: `app --off`, then `app --on` with the new fingerprint.
- **Enough stolen to sign:** the thief can sign too. Tell every owner to run `app --off`.

## What this doesn't solve

- **The websites' own copies** still come from the web server at every visit. Sensitive messages belong in the signed copy.
- **The wallets are still web pages.** A changed wallet page could approve a thief's device or misuse the wallet's key. The signed app can't prevent that.
- **The ÐNode program itself** isn't signed by these keys. An update needs the same file in the store and on GitHub, and the owner's command.
- **The person's computer.** A program running there as the same user can change the ÐNode program or read the browser.
- **Hiding an update.** If the store and GitHub both hold one back, a ÐNode doesn't know. It keeps running the last genuine release.
- **The signers** can sign bad code. `check --source` shows whether it is the public code, not whether that code is good.
- Each release's fingerprint isn't written to Dogecoin yet. Phone and computer apps come after messages work.

## Going back

`dnode.py app --off` removes it from a computer. A bad release is replaced by a newer number with the old code: numbers never go down.
