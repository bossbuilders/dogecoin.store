"""Development seed data. Never runs in production (guarded in the CLI).

Everything here is flagged is_sample=1 or labelled DEV SAMPLE so it can't be
mistaken for real prices, rates or addresses.
"""
import hashlib

from . import fx, settings
from .db import execute, now, query
from .dogecrypto import b58check, ripemd160

CATEGORIES = [
    ("t-shirts", "T-shirts"), ("hoodies", "Hoodies"), ("sweatshirts", "Sweatshirts"), ("hats-caps", "Hats and caps"),
    ("accessories", "Accessories"), ("tech", "Technology merchandise"), ("home-lifestyle", "Home and lifestyle"),
    ("dogecoin", "Dogecoin merchandise"), ("bossos", "BossOS merchandise"), ("drip", "ÐRIP collection"),
    ("custom", "Custom-designed products"),
]
COLLECTIONS = [
    ("founders", "Founders", "The first pieces from Dogecoin.Store."),
    ("essentials", "Essentials", "Everyday pieces in black and gold."),
    ("drip", "ÐRIP", "Statement pieces."),
]
# slug, title, subtitle, category, img, currency, price(minor), colors, sizes, featured, collections
PRODUCTS = [
    ("d-logo-tee-black", "Ð Heavyweight Tee", "Black, gold Ð print", "t-shirts", "tee-black", "DOGE", 0,
     ["Black"], ["S", "M", "L", "XL", "XXL"], 1, ["founders", "essentials"]),
    ("d-logo-tee-white", "Ð Heavyweight Tee", "Bone white, black print", "t-shirts", "tee-white", "DOGE", 0,
     ["Bone"], ["S", "M", "L", "XL"], 0, ["essentials"]),
    ("bossos-hoodie", "BossOS Hoodie", "Brushed fleece, gold embroidery", "bossos", "hoodie", "CAD", 7900,
     ["Black"], ["S", "M", "L", "XL"], 1, ["founders"]),
    ("dog-crewneck", "Do Only Good Crewneck", "Olive black, gold print", "sweatshirts", "crewneck", "DOGE", 0,
     ["Olive black"], ["S", "M", "L", "XL"], 1, ["essentials"]),
    ("d-cap", "Ð Structured Cap", "Embroidered front", "hats-caps", "cap", "DOGE", 0, ["Black"], [], 1, ["essentials"]),
    ("pay-with-d-mug", "Pay with Ð Mug", "Matte black ceramic", "home-lifestyle", "mug", "DOGE", 0, ["Black"], [], 0, []),
    ("shop-create-tote", "Shop. Create. Tote", "Heavy natural canvas", "accessories", "tote", "DOGE", 0, ["Natural"], [], 0, ["essentials"]),
    ("d-sticker-pack", "Ð Sticker Pack", "Four vinyl stickers", "dogecoin", "stickers", "DOGE", 0, [], [], 0, ["founders"]),
    ("d-phone-case", "Ð Phone Case", "Matte black, gold mark", "tech", "phone-case", "DOGE", 0, ["Black"], [], 0, []),
    ("drip-tee", "ÐRIP Tee", "Black, gold drip print", "drip", "drip-tee", "DOGE", 0, ["Black"], ["S", "M", "L", "XL"], 1, ["drip"]),
]
DESC = ("Development sample product. Final materials, sizing and photography come from the chosen supplier "
        "before launch.")


def _dev_address():
    # Valid-format address derived from a hash with no known private key. DEV ONLY: never send real DOGE here.
    h = hashlib.sha256(b"dogecoin.store dev receiving address").digest()
    return b58check(b"\x1e" + ripemd160(h))


def seed():
    if query("SELECT 1 FROM products WHERE is_sample=1 LIMIT 1", one=True):
        return "Already seeded."
    t = now()
    for i, (slug, name) in enumerate(CATEGORIES):
        execute("INSERT OR IGNORE INTO categories(slug, name, sort_order) VALUES (?,?,?)", (slug, name, i))
    for i, (slug, name, desc) in enumerate(COLLECTIONS):
        execute("INSERT OR IGNORE INTO collections(slug, name, description, sort_order) VALUES (?,?,?,?)", (slug, name, desc, i))
    execute("INSERT OR IGNORE INTO sellers(slug, name, description, status, is_house, created_at) VALUES "
            "('dogecoin-store', 'Dogecoin.Store', 'Official merchandise from Dogecoin.Store and BossOS.', 'approved', 1, ?)", (t,))
    house = query("SELECT id FROM sellers WHERE slug='dogecoin-store'", one=True)["id"]
    for n, (slug, title, sub, cat, img, cur, price, colors, sizes, feat, cols) in enumerate(PRODUCTS):
        cid = query("SELECT id FROM categories WHERE slug=?", (cat,), one=True)["id"]
        pid = execute("INSERT INTO products(slug, title, subtitle, description, category_id, seller_id, price_currency, price_minor,"
                      " requires_shipping, status, is_featured, is_sample, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,1,'active',?,1,?,?)",
                      (slug, title, sub, DESC, cid, house, cur, price, feat, t - n * 3600, t)).lastrowid
        execute("INSERT INTO product_images(product_id, path, alt) VALUES (?,?,?)", (pid, f"static:img/products/{img}.svg", f"{title}, {sub}"))
        for c in colors or [""]:
            for s in sizes or [""]:
                execute("INSERT INTO product_variants(product_id, color, size, inventory) VALUES (?,?,?,?)", (pid, c, s, 25))
        for col in cols:
            colid = query("SELECT id FROM collections WHERE slug=?", (col,), one=True)["id"]
            execute("INSERT INTO product_collections(product_id, collection_id) VALUES (?,?)", (pid, colid))
    for name, countries in (("Canada", "CA"), ("United States", "US"), ("International", "*")):
        zid = execute("INSERT INTO shipping_zones(name, countries) VALUES (?,?)", (name, countries)).lastrowid
        execute("INSERT INTO shipping_rates(zone_id, name, currency, price_minor, carrier_note) VALUES (?,?,?,?,?)",
                (zid, "Standard (DEV SAMPLE)", "DOGE", 0, "Development placeholder — set real carrier rates before launch."))
    fx.record("CAD", "0.25", "dev-sample (not a market rate)")
    fx.record("USD", "0.18", "dev-sample (not a market rate)")
    addr = _dev_address()
    if addr:
        settings.set_value("receiving_address", addr)
    settings.set_value("fx_max_age_minutes", 0)  # dev sample rates never go stale
    settings.set_value("announcement", "Development preview: sample products, rates and addresses. Do not send real DOGE.")
    return f"Seeded {len(PRODUCTS)} sample products, {len(CATEGORIES)} categories. Dev receiving address: {addr}"
