"""OG Wallet approvals.

The store writes a DOGE-ACTION message, sends the person's browser to OG Wallet's approval page with
it, and gets the signature back in the browser:

  store page -> {BOSSOS_URL}/wallet/approve#r=<message, return page>
             -> the person reads it and signs with their own key, inside OG Wallet
             -> back to the store page with #ogw_sig=<signature>  (static/js/wallet.js posts the form)

Both halves travel in the URL fragment, which browsers never send to a server, so neither site's
server or logs see them on the way. There is no server-to-server call and nothing to trust: the
store verifies the signature itself against the exact message it wrote, for the exact address,
single use, bound to the browser session that asked. A signature can only return to this site, so
approving a request someone else started doesn't let them in.
"""
import base64
import json

from flask import current_app


def approve_url(message, return_url):
    raw = json.dumps({"message": message, "return_url": return_url}, ensure_ascii=False).encode()
    return (current_app.config["BOSSOS_URL"].rstrip("/") + "/wallet/approve#r="
            + base64.urlsafe_b64encode(raw).decode().rstrip("="))


def return_page(endpoint, **values):
    """This site's own address for a page, always https in production (OG Wallet refuses to return to http)."""
    from flask import url_for
    scheme = "https" if current_app.config["SESSION_COOKIE_SECURE"] else None
    return url_for(endpoint, _external=True, _scheme=scheme, **values)
