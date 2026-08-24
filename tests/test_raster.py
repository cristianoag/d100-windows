from __future__ import annotations

from PIL import Image

from d100.config import ImageConfig
from d100.raster import image_to_raster


def _page(width: int, height: int) -> Image.Image:
    page = Image.new("L", (width, height), 255)
    page.paste(0, (0, 0, width, height // 2))
    return page


def test_page_height_pads_short_pages():
    cfg = ImageConfig(dither="threshold", trim_margins=False, page_height_px=400)
    raster = image_to_raster(_page(100, 50), 800, cfg)
    assert raster.height == 400
    assert raster.row(399) == bytes(800)   # padding is white


def test_page_height_crops_long_pages():
    cfg = ImageConfig(dither="threshold", trim_margins=False, page_height_px=100)
    raster = image_to_raster(_page(100, 200), 800, cfg)
    assert raster.height == 100


def test_page_height_zero_follows_the_document():
    cfg = ImageConfig(dither="threshold", trim_margins=False, page_height_px=0)
    raster = image_to_raster(_page(100, 50), 800, cfg)
    assert raster.height == 400            # 800/100 * 50, aspect preserved
