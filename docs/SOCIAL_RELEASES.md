# Signed ÐSocial releases, and the copy on your own ÐNode

A website sends its code again at every visit, so whoever controls the web server can change it. A ÐNode's copy doesn't come
from the website: it is a release that its signers signed, and the ÐNode opens nothing else.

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

A signer is either of these, mixed as you like:

| | Made in | Good | Bad |
| --- | --- | --- | --- |
| **ÐWallet key** | `https://wallet.dogecoin.store/wallet/release`, also on a phone | Nothing new to keep: the wallet's backup brings it back. It is a key of its own, with no Dogecoin and no link to your address, and no other page can ask for its signature | ÐWallet is a web page. Whoever takes over that server can change the page and sign, or take the key, when you next unlock |
| **Offline key** | `release.py key`, on a computer that is never online | No website can reach it | One file and one passphrase to keep |

**Chosen for now (2027-01-02): the owner's ÐWallet key alone**, so `--need 1` with that one key, and steps 1, 3 and 4 below without the offline parts.
Lose that wallet and its backup, and no update can be signed. More signers can be added at any time ("Changing the signers" below), and ÐNodes follow by themselves.

**Stronger: any 2 of 3**, one ÐWallet key and two offline keys (one is the spare, kept elsewhere). You approve on your phone and a broken-into
website still can't sign by itself. **With ÐWallet keys only, a broken-into wallet site can sign a false release**, which is what signing is there to
prevent. Two ÐWallet keys on the same site don't change that.

1. ÐWallet key: open the page above, unlock, and copy the public key.
2. Offline keys: take `dsocial/release/release.py` to the offline computer on a USB stick. For each key, with its own stick and its own passphrase:
   `python3 release.py key --out /path/to/stick/one.dsocial-key`. Keep the passphrase on paper, away from the stick. Copy the public key.
   Never make or use these on the web server or in a cloud session.
3. Anywhere: `python3 release.py signers --key PUBLIC1 --key PUBLIC2 --key PUBLIC3 --need 2 --out signers.json`
4. Every key signs that list. Offline: `python3 release.py sign signers.json --key /path/to/stick/one.dsocial-key`. ÐWallet: choose the file on the
   same page, compare the keys, sign, and put the line it gives in with `python3 release.py add signers.json --answer '…'`.
5. `signers.json` and ÐWallet's line hold nothing secret. Key files and passphrases never leave their place. The list's fingerprint goes into
   `APP_ROOT` in `deploy/node/dnode.py`, and should also be published in places with separate passwords, so people can compare.

## Making a release

1. Raise `version` in `dsocial/release/settings.json` and merge. GitHub's "ÐSocial rules" run on `main` builds the release itself and shows its fingerprint.
2. At that same commit: `python3 dsocial/release/release.py pack --signers signers.json --out dsocial-app.json`.
3. Each signer signs that file and types the fingerprint **as GitHub shows it**, so a file that was swapped on the way is refused.
   Offline: `python3 release.py sign dsocial-app.json --key …`. ÐWallet: choose the file at `/wallet/release`, then `release.py add dsocial-app.json --answer '…'`.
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
