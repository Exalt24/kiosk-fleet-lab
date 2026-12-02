"""Server side rendering of a promotional slide to a PNG, and QR codes."""
from __future__ import annotations

import io
import os
import textwrap

import segno
from PIL import Image, ImageDraw, ImageFont

W, H = 1024, 600  # a 7 inch tablet in landscape
FONT_CANDIDATES = ["C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                   "DejaVuSans-Bold.ttf", "arialbd.ttf"]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def promo_png(title: str, body: str, bg: str, fg: str) -> bytes:
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 24, H], fill=fg)
    y = 120
    for line in textwrap.wrap(title, 18)[:3]:
        d.text((90, y), line, font=_font(86), fill=fg)
        y += 100
    y += 20
    for line in textwrap.wrap(body, 44)[:3]:
        d.text((90, y), line, font=_font(36), fill=fg)
        y += 50
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def qr_png(url: str, scale: int = 8) -> bytes:
    out = io.BytesIO()
    segno.make(url, error="m").save(out, kind="png", scale=scale, border=2)
    return out.getvalue()
