"""Catalog queries (categories, collections, sellers, products, variants, images)."""
import re

from .db import query

SORTS = {
    "new": "p.created_at DESC, p.id DESC",
    "price_asc": "p.price_minor ASC, p.id",
    "price_desc": "p.price_minor DESC, p.id",
    "name": "p.title COLLATE NOCASE ASC",
}


def slugify(text):
    import unicodedata
    text = text.replace("Ð", "D").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:80] or "item"


def categories(active_only=True):
    return query("SELECT c.*, (SELECT COUNT(*) FROM products p WHERE p.category_id=c.id AND p.status='active') AS n "
                 "FROM categories c " + ("WHERE c.is_active=1 " if active_only else "") + "ORDER BY c.sort_order, c.name")


def category(slug):
    return query("SELECT * FROM categories WHERE slug=? AND is_active=1", (slug,), one=True)


def collections(active_only=True):
    return query("SELECT * FROM collections " + ("WHERE is_active=1 " if active_only else "") + "ORDER BY sort_order, name")


def collection(slug):
    return query("SELECT * FROM collections WHERE slug=? AND is_active=1", (slug,), one=True)


def sellers():
    return query("SELECT s.*, (SELECT COUNT(*) FROM products p WHERE p.seller_id=s.id AND p.status='active') AS n "
                 "FROM sellers s WHERE s.status='approved' ORDER BY s.is_house DESC, s.name")


def seller(slug):
    return query("SELECT * FROM sellers WHERE slug=? AND status='approved'", (slug,), one=True)


def seller_for_business(enterprise_id):
    """The shop linked to a ShopBuilder business, in any state."""
    return query("SELECT * FROM sellers WHERE enterprise_id=?", (enterprise_id,), one=True)


_BASE = ("SELECT p.*, c.name AS category_name, c.slug AS category_slug, s.name AS seller_name, s.slug AS seller_slug, s.is_house AS seller_is_house, "
         "(SELECT path FROM product_images i WHERE i.product_id=p.id ORDER BY sort_order, id LIMIT 1) AS image, "
         "(SELECT alt FROM product_images i WHERE i.product_id=p.id ORDER BY sort_order, id LIMIT 1) AS image_alt "
         "FROM products p LEFT JOIN categories c ON c.id=p.category_id LEFT JOIN sellers s ON s.id=p.seller_id ")


def products(category_id=None, collection_id=None, seller_id=None, q=None, featured=None, sort="new", limit=48, offset=0,
             status="active"):
    where, args = [], []
    if status:
        where.append("p.status=?"); args.append(status)
    if category_id:
        where.append("p.category_id=?"); args.append(category_id)
    if seller_id:
        where.append("p.seller_id=?"); args.append(seller_id)
    if collection_id:
        where.append("p.id IN (SELECT product_id FROM product_collections WHERE collection_id=?)"); args.append(collection_id)
    if featured:
        where.append("p.is_featured=1")
    if q:
        like = "%" + q.replace("%", "").replace("_", "")[:80] + "%"
        where.append("(p.title LIKE ? OR p.subtitle LIKE ? OR p.description LIKE ? OR c.name LIKE ?)")
        args += [like] * 4
    sql = _BASE + ("WHERE " + " AND ".join(where) + " " if where else "") + "ORDER BY " + SORTS.get(sort, SORTS["new"])
    sql += " LIMIT ? OFFSET ?"
    return query(sql, tuple(args) + (int(limit), int(offset)))


def product(slug=None, pid=None, include_inactive=False):
    cond = "p.slug=?" if slug else "p.id=?"
    row = query(_BASE + f"WHERE {cond}" + ("" if include_inactive else " AND p.status='active'"), (slug or pid,), one=True)
    return row


def variants(product_id, active_only=True):
    return query("SELECT * FROM product_variants WHERE product_id=? " + ("AND is_active=1 " if active_only else "") +
                 "ORDER BY sort_order, id", (product_id,))


def variant(vid):
    return query("SELECT * FROM product_variants WHERE id=?", (vid,), one=True)


def images(product_id):
    return query("SELECT * FROM product_images WHERE product_id=? ORDER BY sort_order, id", (product_id,))


def product_collections(product_id):
    return query("SELECT c.* FROM collections c JOIN product_collections pc ON pc.collection_id=c.id WHERE pc.product_id=?",
                 (product_id,))
