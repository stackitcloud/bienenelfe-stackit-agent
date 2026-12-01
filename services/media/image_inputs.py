"""Validate private image inputs without making network requests."""

import base64, binascii, io, re, warnings
from PIL import Image, ImageOps, UnidentifiedImageError
from fastapi import HTTPException

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_ENCODED = 4 * ((MAX_BYTES + 2) // 3) + 100


def decode_image(value, resolve_artifact):
    if value.startswith("data:"):
        match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", value)
        if not match or len(value) > MAX_ENCODED:
            raise HTTPException(422, "Use a PNG, JPEG or WebP image of at most 10 MiB.")
        try:
            data = base64.b64decode(match[2], validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(422, "Invalid image encoding")
    else:
        data = resolve_artifact(value)
    if len(data) > MAX_BYTES:
        raise HTTPException(422, "Image exceeds 10 MiB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if (
                    image.format not in ("PNG", "JPEG", "WEBP")
                    or image.width * image.height > MAX_PIXELS
                    or getattr(image, "n_frames", 1) != 1
                ):
                    raise HTTPException(
                        422, "Use a static PNG, JPEG or WebP image of at most 20 megapixels."
                    )
                image.load()
                normalized = ImageOps.exif_transpose(image).convert("RGB")
                # Rebuild to strip EXIF, comments, color profiles and arbitrary metadata.
                clean = Image.new("RGB", normalized.size)
                clean.paste(normalized)
                return clean
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise HTTPException(422, "The image could not be decoded safely")
