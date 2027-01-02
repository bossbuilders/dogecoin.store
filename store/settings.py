"""Admin-configurable store settings with typed defaults.

Every amount the brief says must be configurable (ecosystem fee, payment window,
confirmations, receiving address, FX policy…) lives here — never hard-coded in views.
"""
import json

from .db import execute, now, query

# key: (type, default, label, help)
DEFAULTS = {
    "store_name": ("str", "Dogecoin.Store", "Store name", ""),
    "tagline": ("str", "Shop. Create. Pay with Ð.", "Tagline", ""),
    "support_email": ("str", "", "Support email", "Shown on support and order pages. Leave blank until a mailbox exists."),
    "receiving_address": ("str", "", "House receiving address",
                          "Bâtisseurs Entrepreneurs' own Dogecoin address for house products. "
                          "Payments go wallet-to-wallet; the store never holds keys."),
    "ecosystem_fee_koinu": ("int", 100_000_000, "Ecosystem fee per order (koinu)",
                            "Shown as its own line at checkout and always paid to the store's wallet (the house receiving address). "
                            "0 turns it off; otherwise at least 0.01."),
    "ecosystem_fee_label": ("str", "Ecosystem fee", "Ecosystem fee label", ""),
    "payment_window_minutes": ("int", 20, "Payment window (minutes)", "Also how long a CAD→DOGE rate stays locked."),
    "required_confirmations": ("int", 6, "Confirmations before an order counts as paid", "Dogecoin targets ~1 block per minute."),
    "late_payment_grace_minutes": ("int", 1440, "Watch for late payments (minutes)", "Late payments go to manual review."),
    "fx_max_age_minutes": ("int", 30, "Max age of an exchange rate for checkout (minutes)", ""),
    "display_currency": ("str", "CAD", "Secondary display currency", "CAD, USD, or blank for none"),
    "checkout_enabled": ("bool", True, "Checkout open", "Turn off to keep browsing but pause orders."),
    "announcement": ("str", "", "Announcement bar", "Short text shown above the header. Blank hides it."),
    "tip_address": ("str", "", "Tip jar address",
                    "A Dogecoin address used ONLY for tips (not the order address). Every payment it receives shows on "
                    "the public tip wall. Blank hides the tip jar."),
    "tip_presets": ("str", "10, 42, 69, 420", "Tip amounts offered (DOGE)", "Comma-separated quick amounts."),
    "ads_address": ("str", "", "Advertising address",
                    "Where ad bookings are paid. Use an address only for ads, separate from orders and tips. Blank closes ad sales."),
    "dogeai_enabled": ("bool", True, "DogeAI on",
                       "Kill switch for the AI executive and the DogeWorld guide. Off stops every AI call immediately."),
    "dogeai_guide_enabled": ("bool", True, "DogeAI talks to players in DogeWorld",
                             "Players get a short-answer guide with no access to business data. Off = only the CEO can talk to it."),
    "dogeai_monthly_token_budget": ("int", 3_000_000, "DogeAI monthly token budget",
                                    "Hard cap on AI tokens per calendar month (input + output, all modes). Calls stop when reached."),
    "dogeai_guide_share_pct": ("int", 30, "Share of the budget players may use (%)",
                               "Keeps player chats from using up the CEO's budget."),
    "dogeai_fallback_providers": ("str", "", "DogeAI stand-in AI providers",
                                  "Used only when the main AI provider is down, in this order: anthropic, openai, gemini. Each needs its key on the "
                                  "server and will receive what DogeAI is told, including sales figures. Blank = no stand-in."),
    "tip_goal_doge": ("int", 0, "Tip jar goal (DOGE)", "Optional milestone shown under the jar. 0 picks the next round number."),
    "wallet_enabled": ("bool", False, "ÐWallet open to everyone",
                       "Non-custodial: keys stay in each person's browser. Off = only admins can open the wallet (to test it)."),
    "social_enabled": ("bool", False, "ÐSocial open to everyone",
                       "Posts, messages and identities on people's own devices and independent relays. Off = only admins and the test link. "
                       "Needs its own address and relays on the server (STORE_SOCIAL_HOST, STORE_SOCIAL_RELAYS)."),
    "wallet_max_send_doge": ("int", 1000, "Wallet: most one payment can send (DOGE)",
                             "Counted on DOGE going to other addresses. 0 = no limit. Start small and raise it."),
    "wallet_daily_send_doge": ("int", 5000, "Wallet: most an address can send per day (DOGE)", "0 = no limit."),
    "tokens_enabled": ("bool", False, "Tokens in ÐWallet",
                       "Shows and sends DRC-20 and Dunes. Needs ÐAWG, caught up and checked. Coins holding Dunes are protected either way."),
    "indexer_two_must_agree": ("bool", False, "Two indexers must agree",
                               "ÐWallet only believes what two different indexers both say. Until a second one is running, everything counts as unknown."),
    "market_enabled": ("bool", False, "Doginals marketplace open", "Listings and purchases in ÐWallet. Needs the Doginals indexer."),
    "market_fee_bps": ("int", 250, "Marketplace fee (basis points)", "250 = 2.5% of the price, paid by the buyer on top. Minimum 0.01 DOGE."),
    "market_fee_address": ("str", "", "Marketplace fee address", "Your Dogecoin address that receives marketplace fees. Blank = no fee."),
    "fee_address": ("str", "", "Platform fee address",
                    "Your Dogecoin address that receives the fees below. Blank = the marketplace fee address. If both are blank, these fees are off."),
    "inscribe_30_doge": ("str", "1.5", "Inscribe: price up to 30 KB (DOGE)",
                         "One price for the customer, network cost included (up to about 0.40). What's left goes to the platform fee address. "
                         "0 = the customer pays only the network."),
    "inscribe_100_doge": ("str", "2.5", "Inscribe: price up to 100 KB (DOGE)", "The network takes up to about 1.31 of it."),
    "inscribe_250_doge": ("str", "5", "Inscribe: price up to 250 KB (DOGE)", "The network takes up to about 3.25 of it."),
    "inscribe_500_doge": ("str", "8", "Inscribe: price up to 500 KB (DOGE)", "The network takes up to about 6.48 of it."),
    "fee_inscribe_doge": ("str", "1", "Inscribe: fee per part of a bigger or private file (DOGE)",
                          "Files over 500 KB and private files go in parts of up to 400 KB plus a manifest. Each pays this on top of the network cost. 0 = no fee."),
    "fee_city_doge": ("str", "1", "Fee to found a city (DOGE)", "A city charter in DogeWorld. 0 = no fee."),
    "fee_build_doge": ("str", "1", "Fee to build or change a building (DOGE)", "Each save of a building on a plot. 0 = no fee."),
    "fee_place_doge": ("str", "1", "Fee to place an item (DOGE)", "Each time an asset is placed on a plot. 0 = no fee."),
    "artist_enabled": ("bool", False, "DogeAI Artist open", "Paid AI design in the Studio (uses the OpenAI key). Credits are bought as a product with “Artist credits” set."),
    "artist_cost_base": ("int", 2, "Artist: credits for a base character", "The first picture a collection's traits are drawn onto."),
    "artist_cost_trait": ("int", 1, "Artist: credits for one trait or background", ""),
    "dweb_enabled": ("bool", False, "ÐWeb open (websites on Dogecoin)",
                     "People can publish websites from ÐWallet. Admins can try it before it's open. Set the gateway address first, or sites have nowhere to open."),
    "dweb_gateway": ("str", "", "ÐWeb gateway address",
                     "Where sites open, such as https://sites.example. Use a web address of its own, not dogecoin.store: these are strangers' pages."),
    "dweb_more": ("str", "", "More ÐWeb gateways",
                  "Other gateways ÐWallet also collects a shop's orders from, comma-separated. Then an order isn't missed when one of them is off."),
    "site_ai_enabled": ("bool", False, "DogeAI drafts websites in ÐWallet",
                        "People describe their page or shop and DogeAI fills in the form; they check and publish it themselves. Uses the players' share of the AI budget."),
    "names_enabled": ("bool", False, "Names open (.doge and .dogecoin)",
                      "People can get, pay and point names from ÐWallet. Needs your own ÐAWG 0.5 or newer that has read every block. Admins can try it before it's open."),
    "network_enabled": ("bool", False, "Ðnode open (node network)",
                        "People can connect their Dogecoin node (and Doginals indexer) to the ecosystem from /network/."),
    "indexer_relay_enabled": ("bool", False, "Ðnode: answer coin checks for other wallets",
                              "Lets OG Wallet on bossbuilders.ca (and other wallets) ask /network/api/v1/indexer/output/<coin> which Doginals and tokens a coin holds, answered by this store's indexers and Ðnode. Read only."),
    "shared_relay_enabled": ("bool", False, "Ðnode: shared wallets for other wallets",
                             "Lets OG Wallet on bossbuilders.ca (and other wallets) make, join, sign and send shared wallets through /network/api/v1/shared/. Every change is signed by a member's key; only public data passes through."),
    "network_wallet_data": ("bool", False, "Ðnode: wallets and payments use nodes",
                            "Off: BlockCypher only (or the server's own Dogecoin node, if one is set up). On: when it can't answer, ÐWallet (and OG Wallet through the store) ask Ðnodes with ÐAWG's address index for coins and history, and send signed payments through them. A trusted node answers alone; otherwise community nodes must agree. Payment checks (orders, tips, ads, refunds, seller payouts) only ever use nodes you trust."),
    "network_wallet_first": ("bool", False, "Ðnode: ask nodes before BlockCypher",
                             "With the setting above on: ask nodes first, for wallets and for payment checks, and use BlockCypher only when they can't answer. Now and then a wallet's coins are also looked up at BlockCypher, to check the nodes."),
    "network_quorum": ("int", 2, "Community indexers that must agree",
                       "When no trusted indexer answers, this many community indexers must give the same answer. Otherwise the wallet stays in safe mode."),
    "network_max_index_lag": ("int", 6, "Ðnode: blocks an indexer may be behind",
                              "An indexer further behind than this isn't asked about Doginals until it catches up."),
    "network_dawg_ok": ("bool", False, "Ðnode: use answers from ÐAWG indexers",
                        "Keep off until ÐAWG matches the current indexer over the whole chain, places included. While off, "
                        "nodes running only ÐAWG are connected but never asked about Doginals."),
    "dnode_asset_max_mb": ("int", 5, "Largest multi-part asset (MB)",
                           "Files over 500 KB are inscribed in parts with a manifest. About 13 DOGE in network fees per MB."),
    "dnode_asset_confirmations": ("int", 6, "Confirmations before an asset counts as published",
                                  "Every part and the manifest must be in a block at least this deep."),
    "dnode_compute_enabled": ("bool", False, "Ðnode compute open",
                              "Business accounts can send jobs, and nodes that opted in run them in a sandbox. Add runners in Admin → Ðnode services first."),
    "dnode_billing_address": ("str", "", "Ðnode billing address",
                              "Your Dogecoin address where businesses pay Ðnode invoices. Use one only for this. Blank = no invoices."),
    "network_payouts_enabled": ("bool", False, "Ðnode payouts on",
                                "Keep off: points only measure time online, which a dishonest node can fake. "
                                "Payouts come back when rewards are based on verified work."),
}


def get(key):
    t, default, *_ = DEFAULTS[key]
    row = query("SELECT value FROM settings WHERE key = ?", (key,), one=True)
    if row is None:
        return default
    v = json.loads(row["value"])
    return {"int": int, "bool": bool, "str": str}[t](v)


def all_settings():
    return {k: get(k) for k in DEFAULTS}


def set_value(key, raw, user_id=None):
    if key not in DEFAULTS:
        raise KeyError(key)
    t = DEFAULTS[key][0]
    if t == "int":
        v = int(str(raw).strip())
        if v < 0:
            raise ValueError("must be 0 or more")
    elif t == "bool":
        v = str(raw).lower() in ("1", "true", "on", "yes")
    else:
        v = str(raw).strip()
        if key.endswith("_doge") and v:
            from .money import parse_doge
            parse_doge(v)                                     # a typing mistake must never become a price
    execute("INSERT INTO settings(key, value, updated_at, updated_by) VALUES (?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (key, json.dumps(v), now(), user_id))
    return v
