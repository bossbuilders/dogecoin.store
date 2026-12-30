"""Image upload sanitizing: decode with Pillow, strip metadata, re-encode to WebP, random-content-addressed name."""
import hashlib
import io
from pathlib import Path

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED = ("JPEG", "PNG", "WEBP")          # nothing else is even opened: most holes in image libraries are in rare formats
MAX_SIDE = 2400
Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard


class UploadError(Exception):
    pass


def save_image(file_storage):
    raw = file_storage.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    if not raw or len(raw) > current_app.config["MAX_CONTENT_LENGTH"]:
        raise UploadError("Images must be under 12 MB.")
    try:
        probe = Image.open(io.BytesIO(raw), formats=ALLOWED)
        fmt = probe.format
        probe.verify()
        img = Image.open(io.BytesIO(raw), formats=ALLOWED)
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise UploadError("That file isn't a JPEG, PNG or WebP image.")
    if fmt not in ALLOWED:
        raise UploadError("Use a JPEG, PNG or WebP image.")
    img = ImageOps.exif_transpose(img)
    img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "WEBP", quality=86, method=4)   # re-encode: drops EXIF/GPS and any appended payload
    data = out.getvalue()
    name = hashlib.sha256(data).hexdigest()[:32] + ".webp"
    path = Path(current_app.config["UPLOAD_DIR"]) / name
    if not path.exists():
        path.write_bytes(data)
    return name
