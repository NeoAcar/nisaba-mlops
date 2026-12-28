"""Photo intake: validation, de-duplication, quality checks and local storage.

Original photos stay on local disk. Only IDs and structured analysis results
are ever passed to the hosted assistant.
"""
from __future__ import annotations

import hashlib
import io
import sqlite3

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from . import clock, db, records
from .errors import InvalidInput, NotFound
from .settings import get_settings

ALLOWED_FORMATS = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png"), "WEBP": ("image/webp", ".webp")}
MIN_SIDE = 64
GPS_IFD = 0x8825
KIND_HINTS = ("fruit", "leaf", "unknown")
SAMPLE_UNITS = ("row", "plant", "truss", "meter")

# Reference ranges are loose on purpose; they flag photos for review, never reject them.
DARK_BELOW, BRIGHT_ABOVE, BLURRY_BELOW = 45.0, 215.0, 60.0


def image_quality(image: Image.Image) -> dict:
    gray = ImageOps.exif_transpose(image).convert("L")
    gray.thumbnail((512, 512))
    a = np.asarray(gray, dtype=np.float32)
    lap = (a[1:-1, :-2] + a[1:-1, 2:] + a[:-2, 1:-1] + a[2:, 1:-1] - 4 * a[1:-1, 1:-1])
    quality = {
        "brightness": round(float(a.mean()), 2),
        "contrast": round(float(a.std()), 2),
        "sharpness": round(float(lap.var()), 2),
    }
    flags = []
    if quality["brightness"] < DARK_BELOW:
        flags.append("too_dark")
    if quality["brightness"] > BRIGHT_ABOVE:
        flags.append("too_bright")
    if quality["sharpness"] < BLURRY_BELOW:
        flags.append("possibly_blurry")
    quality["flags"] = flags
    return quality


def without_location(data: bytes, image: Image.Image) -> bytes:
    """Phone photos carry GPS coordinates; the grower's location is not needed, so it is not stored."""
    exif = image.getexif()
    if not exif.get_ifd(GPS_IFD):
        return data
    del exif[GPS_IFD]
    out = io.BytesIO()
    options = {"quality": "keep"} if image.format == "JPEG" else {"lossless": True} if image.format == "WEBP" else {}
    image.save(out, format=image.format, exif=exif, **options)
    return out.getvalue()


def _coverage(conn: sqlite3.Connection, amount, row) -> tuple[float | None, int | None]:
    """How many sample units the photo covers (e.g. 2 trusses, 1.5 m) and which row it was taken in."""
    if amount is not None and amount != "":
        try:
            amount = float(amount)
        except (TypeError, ValueError) as exc:
            raise InvalidInput(f"sample_amount must be a number, got {amount!r}") from exc
        if not 0 < amount <= 1000:
            raise InvalidInput("sample_amount must be between 0 and 1000")
    else:
        amount = None
    if row is not None and row != "":
        try:
            row = int(row)
        except (TypeError, ValueError) as exc:
            raise InvalidInput(f"row_number must be a whole number, got {row!r}") from exc
        count = records.ensure_field(conn).get("row_count")
        if row < 1 or (count and row > count):
            raise InvalidInput(f"row_number must be between 1 and {count or 'the row count'}")
    else:
        row = None
    return amount, row


def save_media(conn: sqlite3.Connection, data: bytes, *, filename: str | None = None,
               kind_hint: str = "unknown", sample_id: str | None = None, sample_unit: str | None = None,
               sample_amount: float | None = None, row_number: int | None = None,
               capture_time: str | None = None, note: str | None = None, origin: str = "upload") -> dict:
    s = get_settings()
    records.ensure_field(conn)
    if not data:
        raise InvalidInput("Empty upload")
    if len(data) > s.max_upload_bytes:
        raise InvalidInput(f"Photo is larger than {s.max_upload_bytes // (1024 * 1024)} MB")
    if kind_hint not in KIND_HINTS:
        raise InvalidInput(f"kind_hint must be one of {KIND_HINTS}")
    if sample_unit is not None and sample_unit not in SAMPLE_UNITS:
        raise InvalidInput(f"sample_unit must be one of {SAMPLE_UNITS}")
    sample_amount, row_number = _coverage(conn, sample_amount, row_number)
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise InvalidInput("The file is not a readable JPEG, PNG or WebP image") from exc
    if image.format not in ALLOWED_FORMATS:
        raise InvalidInput(f"Unsupported image format {image.format}; use JPEG, PNG or WebP")
    oriented = ImageOps.exif_transpose(image)
    width, height = oriented.size
    if min(width, height) < MIN_SIDE:
        raise InvalidInput(f"Photo is too small ({width}x{height}); at least {MIN_SIDE}px per side is needed")
    capture = None
    if capture_time:
        try:
            capture_dt = clock.parse_time(capture_time)
        except ValueError as exc:
            raise InvalidInput("capture_time is not an ISO date/time") from exc
        if capture_dt > clock.replay_now(conn) + records.MAX_FUTURE_SKEW:
            raise InvalidInput("capture_time is after the current field time")
        capture = clock.iso(capture_dt)
    else:
        capture = clock.iso(clock.replay_now(conn))  # field time of upload; the grower can correct it

    digest = hashlib.sha256(data).hexdigest()
    existing = conn.execute("SELECT * FROM media WHERE sha256 = ?", (digest,)).fetchone()
    if existing is not None:
        return {**_media_out(existing), "duplicate": True}

    content_type, ext = ALLOWED_FORMATS[image.format]
    folder = s.media_dir / digest[:2]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}{ext}"
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(without_location(data, image))
        tmp.replace(path)
    quality = image_quality(image)
    cur = conn.execute(
        "INSERT INTO media(field_id, sha256, path, original_name, content_type, width, height, kind_hint,"
        " sample_id, sample_unit, sample_amount, row_number, capture_time, uploaded_at, note, quality, origin)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (records.FIELD_ID, digest, str(path.relative_to(s.media_dir)), (filename or "")[:200] or None,
         content_type, width, height, kind_hint, sample_id or None, sample_unit, sample_amount, row_number, capture,
         clock.wall_iso(), note, db.dumps(quality), origin),
    )
    return {**get_media(conn, cur.lastrowid), "duplicate": False}


def _media_out(row: sqlite3.Row) -> dict:
    data = db.row_to_dict(row, ("quality",))
    data["sample_key"] = data["sample_id"] or f"media-{data['id']}"
    return data


def get_media(conn: sqlite3.Connection, media_id: int) -> dict:
    row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        raise NotFound(f"No photo with id {media_id}")
    return _media_out(row)


def media_file(media: dict):
    return get_settings().media_dir / media["path"]


def list_media(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute("SELECT * FROM media ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_media_out(r) for r in rows]


def update_media(conn: sqlite3.Connection, media_id: int, changes: dict) -> dict:
    get_media(conn, media_id)
    allowed = {"kind_hint", "sample_id", "sample_unit", "sample_amount", "row_number", "capture_time", "note"}
    unknown = set(changes) - allowed
    if unknown:
        raise InvalidInput(f"Cannot change {sorted(unknown)}")
    if "kind_hint" in changes and changes["kind_hint"] not in KIND_HINTS:
        raise InvalidInput(f"kind_hint must be one of {KIND_HINTS}")
    if changes.get("sample_unit") not in (None, *SAMPLE_UNITS):
        raise InvalidInput(f"sample_unit must be one of {SAMPLE_UNITS}")
    if "sample_amount" in changes or "row_number" in changes:
        current = get_media(conn, media_id)
        amount, row = _coverage(conn, changes.get("sample_amount", current["sample_amount"]),
                                changes.get("row_number", current["row_number"]))
        changes = {**changes, "sample_amount": amount, "row_number": row}
    if changes.get("capture_time"):
        try:
            taken = clock.parse_time(changes["capture_time"])
        except ValueError as exc:
            raise InvalidInput("capture_time is not an ISO date/time") from exc
        if taken > clock.replay_now(conn) + records.MAX_FUTURE_SKEW:
            raise InvalidInput("capture_time is after the current field time")
        changes = {**changes, "capture_time": clock.iso(taken)}
    for key, value in changes.items():
        conn.execute(f"UPDATE media SET {key} = ? WHERE id = ?", (value, media_id))
    return get_media(conn, media_id)
