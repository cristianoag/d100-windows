from __future__ import annotations

import dataclasses

from PIL import Image

from d100.config import Config
from d100.job import job_stream, rasterize


def _config(**escpos: object) -> Config:
    config = Config()
    config.printer.dialect = "escpos"
    config.printer.width_px = 64
    config.image.page_height_px = 32
    config.image.fit = "contain"
    config.image.trim_margins = False
    config.escpos = dataclasses.replace(config.escpos, feed_lines=0, **escpos)
    return config


def _stream(config: Config, pages: int, **kwargs: object) -> bytes:
    images = [Image.new("L", (64, 32), 255) for _ in range(pages)]
    stats = {"pages": 0, "rows": 0}
    return b"".join(job_stream(rasterize(images, config), config, stats, **kwargs))


def test_continuous_roll_streams_pages_as_one_job():
    config = _config(form_feed="none")
    data = _stream(config, pages=3)
    assert data.count(b"\x1b\x40") == 1        # a single ESC @ for the whole job


def test_die_cut_labels_position_every_page():
    config = _config(form_feed="gs_ff", form_feed_at="start")
    data = _stream(config, pages=3)
    assert data.count(b"\x1b\x40") == 1        # ESC @ once per job, not per page
    assert data.count(b"\x1d\x0c") == 3        # each page positions first


def test_skip_first_form_feed_only_skips_page_one():
    config = _config(form_feed="gs_ff", form_feed_at="start")
    data = _stream(config, pages=3, skip_first_form_feed=True)
    assert data.count(b"\x1b\x40") == 1
    assert data.count(b"\x1d\x0c") == 2        # pages 2 and 3 still reposition
    assert not data.startswith(b"\x1b\x40\x1d\x0c")


def test_form_feed_at_end_positions_after_every_page():
    config = _config(form_feed="gs_ff", form_feed_at="end")
    data = _stream(config, pages=2)
    assert data.count(b"\x1d\x0c") == 2
    assert data.endswith(b"\x1d\x0c")
