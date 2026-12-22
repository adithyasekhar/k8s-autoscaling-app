"""Resize and re-encode one image. Pure CPU work: this is what makes the service scale on real load."""
from __future__ import annotations

import io

from PIL import Image, ImageOps, UnidentifiedImageError

FORMATS = {"webp": "image/webp", "jpeg": "image/jpeg", "png": "image/png"}
MAX_PIXELS = 40_000_000  # about 7300 x 5500; a tiny file can declare a huge canvas (a "decompression bomb")


class BadImage(ValueError):
    """The upload isn't an image this service can process; the message is safe to show to the caller."""


def optimize(data: bytes, width: int, fmt: str = "webp", quality: int = 80) -> tuple[bytes, int, int]:
    """Returns (encoded bytes, width, height). Never enlarges, keeps the aspect ratio, and drops metadata
    such as GPS coordinates after applying the camera's rotation flag."""
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as im:
            if im.width * im.height > MAX_PIXELS:  # known from the header, before any pixel is decoded
                raise BadImage(f"image is too large: {im.width}x{im.height} pixels")
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGB" if fmt == "jpeg" or not im.has_transparency_data else "RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError) as e:
        raise BadImage("not a JPEG, PNG or WebP image") from e
    except (OSError, SyntaxError) as e:  # Pillow's errors for truncated or corrupt files
        raise BadImage("the image file is damaged") from e
    if width < im.width:
        im = im.resize((width, max(1, round(im.height * width / im.width))), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, format=fmt.upper(), **({} if fmt == "png" else {"quality": quality}))
    return out.getvalue(), im.width, im.height
