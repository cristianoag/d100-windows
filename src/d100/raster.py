"""Grayscale page image -> 1-bit printer raster."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from PIL import Image, ImageOps

from .config import ImageConfig

_TO_BITS = tuple(0 if v else 1 for v in range(256))  # PIL "L" from "1": 0 = black -> bit 1


@dataclass(frozen=True)
class Raster:
    """A page rendered to 1-bit dots. ``pixels`` holds ``width * height`` 0/1 bytes."""

    width: int
    height: int
    pixels: bytes

    def row(self, index: int) -> bytes:
        start = index * self.width
        return self.pixels[start : start + self.width]

    def rows(self) -> Iterator[bytes]:
        for index in range(self.height):
            yield self.row(index)


def prepare_page(image: Image.Image, width: int, cfg: ImageConfig) -> Image.Image:
    """Normalise a page image: grayscale, rotate, trim, scale, pad to ``width``."""
    page = image.convert("L")

    if cfg.invert:
        page = ImageOps.invert(page)
    if cfg.rotate:
        # PIL rotates counter-clockwise; users think clockwise.
        page = page.rotate(-cfg.rotate, expand=True, fillcolor=255)
    if cfg.trim_margins:
        page = _trim(page, cfg.trim_tolerance)
    if page.width == 0 or page.height == 0:
        return Image.new("L", (width, 1), 255)

    if page.width != width:
        height = max(1, round(page.height * width / page.width))
        height = min(height, cfg.max_height_px)
        page = page.resize((width, height), Image.LANCZOS)
    if page.height > cfg.max_height_px:
        page = page.crop((0, 0, width, cfg.max_height_px))
    return page


def _trim(page: Image.Image, tolerance: int) -> Image.Image:
    mask = page.point(lambda v: 255 if v < tolerance else 0, "L")
    box = mask.getbbox()
    return page.crop(box) if box else page.crop((0, 0, 0, 0))


def _place(page: Image.Image, width: int, align: str) -> Image.Image:
    if page.width == width:
        return page
    canvas = Image.new("L", (width, page.height), 255)
    if align == "right":
        left = width - page.width
    elif align == "left":
        left = 0
    else:
        left = (width - page.width) // 2
    canvas.paste(page, (max(0, left), 0))
    return canvas


def _fit_height(page: Image.Image, height: int) -> Image.Image:
    """Pad with white or crop so the page is exactly ``height`` dot rows."""
    if height <= 0 or page.height == height:
        return page
    if page.height > height:
        return page.crop((0, 0, page.width, height))
    canvas = Image.new("L", (page.width, height), 255)
    canvas.paste(page, (0, 0))
    return canvas


def _to_bilevel(page: Image.Image, cfg: ImageConfig) -> Image.Image:
    if cfg.dither == "floyd":
        return page.convert("1")  # Pillow uses Floyd-Steinberg by default
    if cfg.dither == "threshold":
        return page.point(lambda v: 255 if v >= cfg.threshold else 0, "L").convert("1", dither=Image.NONE)
    return page.convert("1", dither=Image.NONE)


def image_to_raster(image: Image.Image, width: int, cfg: ImageConfig) -> Raster:
    """Render ``image`` into a printable raster exactly ``width`` dots wide."""
    if width % 8:
        raise ValueError("width must be a multiple of 8")
    page = prepare_page(image, width, cfg)
    page = _place(page, width, cfg.align)
    page = _fit_height(page, cfg.page_height_px)
    bilevel = _to_bilevel(page, cfg)
    # "1" -> "L" gives 0 (black) or 255 (white); map black to 1.
    pixels = bilevel.convert("L").point(_TO_BITS, "L").tobytes()
    height = len(pixels) // width
    return Raster(width=width, height=height, pixels=pixels[: width * height])


def blank_rows(width: int, count: int) -> Iterator[bytes]:
    empty = b"\x00" * width
    for _ in range(count):
        yield empty
