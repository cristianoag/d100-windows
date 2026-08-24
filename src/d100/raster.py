"""Grayscale page image -> 1-bit printer raster."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterator

from PIL import Image, ImageOps

from .config import ImageConfig

log = logging.getLogger(__name__)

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


def normalize_page(image: Image.Image, cfg: ImageConfig) -> Image.Image:
    """Grayscale, invert, rotate and trim, without resizing."""
    page = image.convert("L")
    if cfg.invert:
        page = ImageOps.invert(page)
    if cfg.rotate:
        # PIL rotates counter-clockwise; users think clockwise.
        page = page.rotate(-cfg.rotate, expand=True, fillcolor=255)
    if cfg.trim_margins:
        page = _trim(page, cfg.trim_tolerance)
    return page


def prepare_page(image: Image.Image, width: int, cfg: ImageConfig) -> Image.Image:
    """Normalise a page image and scale it to fill ``width``."""
    page = normalize_page(image, cfg)
    if page.width == 0 or page.height == 0:
        return Image.new("L", (width, 1), 255)
    if page.width != width:
        height = max(1, round(page.height * width / page.width))
        page = page.resize((width, min(height, cfg.max_height_px)), Image.LANCZOS)
    if page.height > cfg.max_height_px:
        page = page.crop((0, 0, width, cfg.max_height_px))
    return page


def _trim(page: Image.Image, tolerance: int) -> Image.Image:
    mask = page.point(lambda v: 255 if v < tolerance else 0, "L")
    box = mask.getbbox()
    return page.crop(box) if box else page.crop((0, 0, 0, 0))


def _offset(total: int, part: int, mode: str) -> int:
    if mode in ("left", "top"):
        return 0
    if mode in ("right", "bottom"):
        return max(0, total - part)
    return max(0, (total - part) // 2)


def _place(page: Image.Image, width: int, align: str) -> Image.Image:
    if page.width == width:
        return page
    canvas = Image.new("L", (width, page.height), 255)
    canvas.paste(page, (_offset(width, page.width, align), 0))
    return canvas


def _fit_height(page: Image.Image, height: int) -> Image.Image:
    """Pad with white or crop so the page is exactly ``height`` dot rows."""
    if height <= 0 or page.height == height:
        return page
    if page.height > height:
        log.warning(
            "page is %d dot rows but image.page_height_px is %d - %d rows cropped "
            "from the bottom; use fit=contain to scale it down instead",
            page.height, height, page.height - height,
        )
        return page.crop((0, 0, page.width, height))
    canvas = Image.new("L", (page.width, height), 255)
    canvas.paste(page, (0, 0))
    return canvas


def _contain(image: Image.Image, width: int, height: int, cfg: ImageConfig) -> Image.Image:
    """Scale to fit inside ``width`` x ``height`` without distorting or cropping."""
    page = normalize_page(image, cfg)
    if page.width == 0 or page.height == 0:
        return Image.new("L", (width, height), 255)
    scale = min(width / page.width, height / page.height)
    size = (max(1, round(page.width * scale)), max(1, round(page.height * scale)))
    scaled = page.resize(size, Image.LANCZOS)
    canvas = Image.new("L", (width, height), 255)
    canvas.paste(scaled, (_offset(width, size[0], cfg.align), _offset(height, size[1], cfg.valign)))
    return canvas


def _cover(image: Image.Image, width: int, height: int, cfg: ImageConfig) -> Image.Image:
    """Scale to fill ``width`` x ``height`` without distorting, cropping the overflow."""
    page = normalize_page(image, cfg)
    if page.width == 0 or page.height == 0:
        return Image.new("L", (width, height), 255)
    scale = max(width / page.width, height / page.height)
    size = (max(width, round(page.width * scale)), max(height, round(page.height * scale)))
    scaled = page.resize(size, Image.LANCZOS)
    left = _offset(size[0], width, cfg.align)
    top = _offset(size[1], height, cfg.valign)
    lost_x, lost_y = size[0] - width, size[1] - height
    if lost_x or lost_y:
        log.warning(
            "fit=cover discarded %d dots horizontally and %d vertically "
            "(%s/%s edge); use fit=contain to keep the whole page",
            lost_x, lost_y, cfg.align, cfg.valign,
        )
    return scaled.crop((left, top, left + width, top + height))


def _fill(image: Image.Image, width: int, height: int, cfg: ImageConfig) -> Image.Image:
    """Stretch to exactly ``width`` x ``height``, distorting the aspect ratio."""
    page = normalize_page(image, cfg)
    if page.width == 0 or page.height == 0:
        return Image.new("L", (width, height), 255)
    return page.resize((width, height), Image.LANCZOS)


def _shift_vertical(page: Image.Image, dots: int, keep_height: bool) -> Image.Image:
    """Move the content down (positive) or up (negative) inside the page."""
    if dots == 0:
        return page
    height = page.height if keep_height else max(1, page.height + dots)
    canvas = Image.new("L", (page.width, height), 255)
    canvas.paste(page, (0, dots))
    return canvas


def _to_bilevel(page: Image.Image, cfg: ImageConfig) -> Image.Image:
    if cfg.dither == "floyd":
        return page.convert("1")  # Pillow uses Floyd-Steinberg by default
    if cfg.dither == "threshold":
        return page.point(lambda v: 255 if v >= cfg.threshold else 0, "L").convert("1", dither=Image.NONE)
    return page.convert("1", dither=Image.NONE)


_SCALERS = {"contain": _contain, "cover": _cover, "fill": _fill}


def image_to_raster(image: Image.Image, width: int, cfg: ImageConfig) -> Raster:
    """Render ``image`` into a printable raster exactly ``width`` dots wide."""
    if width % 8:
        raise ValueError("width must be a multiple of 8")

    target_height = max(0, cfg.page_height_px)
    scaler = _SCALERS.get(cfg.fit)
    if scaler and target_height:
        page = scaler(image, width, target_height, cfg)
    else:
        page = prepare_page(image, width, cfg)
        page = _place(page, width, cfg.align)
        page = _fit_height(page, target_height)

    page = _shift_vertical(page, cfg.top_offset_dots, keep_height=bool(target_height))

    bilevel = _to_bilevel(page, cfg)
    # "1" -> "L" gives 0 (black) or 255 (white); map black to 1.
    pixels = bilevel.convert("L").point(_TO_BITS, "L").tobytes()
    height = len(pixels) // width
    return Raster(width=width, height=height, pixels=pixels[: width * height])


def blank_rows(width: int, count: int) -> Iterator[bytes]:
    empty = b"\x00" * width
    for _ in range(count):
        yield empty
