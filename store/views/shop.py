"""Storefront: home, shop, categories, collections, sellers, product pages, info pages."""
from flask import Blueprint, abort, redirect, render_template, request, url_for

from .. import catalog

bp = Blueprint("shop", __name__)


@bp.get("/")
def home():
    return render_template("home.html",
                           featured=catalog.products(featured=True, limit=8),
                           new=catalog.products(sort="new", limit=8),
                           collections=catalog.collections())


@bp.get("/shop")
def shop():
    q = (request.args.get("q") or "").strip()[:80]
    sort = request.args.get("sort", "new")
    cat = catalog.category(request.args.get("category", "")) if request.args.get("category") else None
    col = catalog.collection(request.args.get("collection", "")) if request.args.get("collection") else None
    items = catalog.products(category_id=cat["id"] if cat else None, collection_id=col["id"] if col else None, q=q or None,
                             sort=sort, limit=96)
    title = cat["name"] if cat else col["name"] if col else (f"Results for “{q}”" if q else "Shop all")
    return render_template("shop.html", items=items, q=q, sort=sort, cat=cat, col=col, title=title,
                           description=cat["description"] if cat else col["description"] if col else "")


@bp.get("/new")
def new_arrivals():
    return render_template("shop.html", items=catalog.products(sort="new", limit=48), title="New arrivals", sort="new",
                           q="", cat=None, col=None, description="The latest additions to the store.")


@bp.get("/featured")
def featured():
    return render_template("shop.html", items=catalog.products(featured=True, limit=48), title="Featured", sort="new",
                           q="", cat=None, col=None, description="")


@bp.get("/category/<slug>")
def category(slug):
    c = catalog.category(slug) or abort(404)
    return render_template("shop.html", items=catalog.products(category_id=c["id"], limit=96), title=c["name"], sort="new",
                           q="", cat=c, col=None, description=c["description"])


@bp.get("/collections")
def collections():
    return render_template("collections.html", collections=catalog.collections())


@bp.get("/collections/<slug>")
def collection(slug):
    c = catalog.collection(slug) or abort(404)
    return render_template("shop.html", items=catalog.products(collection_id=c["id"], limit=96), title=c["name"], sort="new",
                           q="", cat=None, col=c, description=c["description"])


@bp.get("/sellers")
def sellers():
    return render_template("sellers.html", sellers=catalog.sellers())


@bp.get("/sellers/<slug>")
def seller(slug):
    s = catalog.seller(slug) or abort(404)
    return render_template("shop.html", items=catalog.products(seller_id=s["id"], limit=96), title=s["name"], sort="new",
                           q="", cat=None, col=None, description=s["description"])


@bp.get("/product/<slug>")
def product(slug):
    p = catalog.product(slug=slug) or abort(404)
    vs = catalog.variants(p["id"])
    colors = list(dict.fromkeys(v["color"] for v in vs if v["color"]))
    sizes = list(dict.fromkeys(v["size"] for v in vs if v["size"]))
    related = [r for r in catalog.products(category_id=p["category_id"], limit=5) if r["id"] != p["id"]][:4]
    return render_template("product.html", p=p, variants=vs, images=catalog.images(p["id"]), colors=colors, sizes=sizes,
                           related=related, share=_share(p))


def _share(p):
    """ÐTag share-and-earn box: what this visitor would earn by sharing, and their link."""
    from .. import splits
    from ..security import current_user
    if not any(g["kind"] == "sharers" for g in splits.groups(p["id"])):
        return None
    me = current_user()
    wallet = me["wallet_address"] if me else None
    offer = splits.sharer_offer(p["id"], wallet)
    best = max((g for g in splits.groups(p["id"]) if g["kind"] == "sharers"), key=lambda g: g["bps"])
    link = url_for("shop.product", slug=p["slug"], ref=splits.ref_code(me), _external=True) if wallet else None
    return {"offer": offer, "best": best, "link": link, "signed_in": bool(me), "wallet": wallet}


PAGES = {
    "about": "About Dogecoin.Store",
    "dogecoin-payments": "Paying with Dogecoin",
    "shipping-returns": "Shipping and returns",
    "support": "Support",
    "design-your-own": "Design your own",
}


@bp.get("/<any(about, 'dogecoin-payments', 'shipping-returns', support, 'design-your-own'):page>")
def info(page):
    from ..db import query
    zones = query("SELECT z.*, (SELECT COUNT(*) FROM shipping_rates r WHERE r.zone_id=z.id AND r.is_active=1) AS n "
                  "FROM shipping_zones z WHERE z.seller_id IS NULL ORDER BY sort_order") if page == "shipping-returns" else []
    return render_template(f"pages/{page}.html", title=PAGES[page], zones=zones)


# One set of terms for everything Bâtisseurs Entrepreneurs Inc. runs: Dogecoin.Store is named in it (Schedule C).
# People agree to it at checkout and sign-up. We send people to it instead of keeping a copy, so the two sites can never show different versions.
LEGAL_URL = "https://bossbuilders.ca/legal"


@bp.get("/terms")
@bp.get("/privacy")
@bp.get("/legal")  # nearest the function = the address url_for uses
def legal():
    return redirect(LEGAL_URL)
