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


def test_contain_never_crops_a_tall_page():
    # A 1:3 page cannot fill a 1:1.5 label, so it is scaled down to fit.
    cfg = ImageConfig(dither="threshold", trim_margins=False, fit="contain", page_height_px=1200)
    raster = image_to_raster(Image.new("L", (100, 300), 0), 800, cfg)
    assert raster.width == 800
    assert raster.height == 1200
    # 400 dots wide (1200/3), centred: white margins either side, no cropping.
    assert raster.row(600)[:150] == bytes(150)
    assert raster.row(600)[400] == 1


def test_contain_matches_width_when_the_aspect_matches():
    cfg = ImageConfig(dither="threshold", trim_margins=False, fit="contain", page_height_px=1200)
    raster = image_to_raster(Image.new("L", (200, 300), 0), 800, cfg)
    assert raster.height == 1200
    assert raster.row(0) == bytes([1] * 800)   # fills the label exactly


def test_contain_valign_bottom():
    cfg = ImageConfig(
        dither="threshold", trim_margins=False, fit="contain",
        page_height_px=1200, valign="bottom",
    )
    raster = image_to_raster(Image.new("L", (800, 300), 0), 800, cfg)
    assert raster.row(0) == bytes(800)             # padding at the top
    assert raster.row(1199) == bytes([1] * 800)    # content at the bottom


def test_top_offset_moves_content_down_without_changing_height():
    cfg = ImageConfig(
        dither="threshold", trim_margins=False, fit="contain",
        page_height_px=1200, top_offset_dots=20,
    )
    raster = image_to_raster(Image.new("L", (800, 1200), 0), 800, cfg)
    assert raster.height == 1200
    assert raster.row(0) == bytes(800)             # 20 blank rows inserted
    assert raster.row(19) == bytes(800)
    assert raster.row(20) == bytes([1] * 800)


def test_cover_fills_the_label_and_crops_the_overflow():
    # A4-ish 1:1.414 page onto a 1:1.5 label: cover scales on height and crops
    # the sides, leaving no white margin anywhere.
    page = Image.new("L", (210, 297), 0)
    cfg = ImageConfig(dither="threshold", trim_margins=False, fit="cover", page_height_px=1200)
    raster = image_to_raster(page, 800, cfg)
    assert raster.height == 1200
    assert raster.row(0) == bytes([1] * 800)
    assert raster.row(1199) == bytes([1] * 800)


def test_fill_stretches_to_the_exact_page():
    page = Image.new("L", (210, 297), 0)
    cfg = ImageConfig(dither="threshold", trim_margins=False, fit="fill", page_height_px=1200)
    raster = image_to_raster(page, 800, cfg)
    assert raster.width == 800
    assert raster.height == 1200
    assert raster.row(600) == bytes([1] * 800)


def test_negative_top_offset_moves_content_up():
    page = Image.new("L", (800, 1200), 255)
    page.paste(0, (0, 100, 800, 1200))             # 100 blank rows, then black
    cfg = ImageConfig(
        dither="threshold", trim_margins=False, fit="contain",
        page_height_px=1200, top_offset_dots=-40,
    )
    raster = image_to_raster(page, 800, cfg)
    assert raster.height == 1200
    assert raster.row(59) == bytes(800)            # content pulled up by 40 rows
    assert raster.row(60) == bytes([1] * 800)
