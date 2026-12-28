"""Untrusted image bytes in, clean image out."""

import io

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

from ..config import get_settings

MAX_PIXELS = 50_000_000
FORMATS = ("JPEG", "PNG", "WEBP")


def read_upload(file: UploadFile, longest: int = 2048) -> Image.Image:
    """Checks size and real format, applies the EXIF rotation and drops all metadata (GPS included)."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"The photo is larger than {get_settings().max_upload_mb} MB.")
    try:
        image = Image.open(io.BytesIO(data), formats=FORMATS)
        if image.width * image.height > MAX_PIXELS:
            raise HTTPException(413, "The photo has too many pixels.")
        image = ImageOps.exif_transpose(image)
        image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(415, "Upload a JPEG, PNG or WebP photo.") from exc
    if min(image.size) < 64:
        raise HTTPException(422, "The photo is too small.")
    has_alpha = "A" in image.getbands() or "transparency" in image.info
    clean = image.convert("RGBA" if has_alpha else "RGB")
    clean.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    clean.info.clear()
    return clean


def on_white(image: Image.Image) -> Image.Image:
    if image.mode != "RGBA":
        return image.convert("RGB")
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.getchannel("A"))
    return flat


def to_jpeg(image: Image.Image, longest: int = 1024) -> bytes:
    flat = on_white(image)
    flat.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    flat.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def to_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
