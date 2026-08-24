from __future__ import annotations

import dataclasses

import pytest
from PIL import Image

from d100 import server
from d100.config import Config


@pytest.fixture(autouse=True)
def reset_first_job():
    server._first_job = True
    yield
    server._first_job = True


def _config(**escpos: object) -> Config:
    config = Config()
    config.printer.dialect = "escpos"
    config.escpos = dataclasses.replace(config.escpos, **escpos)
    return config


def _capture(monkeypatch) -> list[bool]:
    seen: list[bool] = []

    class _Result:
        pages = 1
        rows = 1
        bytes_sent = 1

    def fake_print_pages(pages, config, link=None, skip_first_form_feed=False):
        list(pages)
        seen.append(skip_first_form_feed)
        return _Result()

    monkeypatch.setattr(server, "print_pages", fake_print_pages)
    return seen


def _png(width: int = 8, height: int = 8) -> bytes:
    import io

    buffer = io.BytesIO()
    Image.new("L", (width, height), 255).save(buffer, format="PNG")
    return buffer.getvalue()


def test_first_job_skips_the_form_feed_when_enabled(monkeypatch):
    seen = _capture(monkeypatch)
    config = _config(form_feed="gs_ff", form_feed_at="start", form_feed_skip_first=True)

    server.handle_job(_png(), config)
    server.handle_job(_png(), config)

    assert seen == [True, False]


def test_form_feed_is_kept_when_the_option_is_off(monkeypatch):
    seen = _capture(monkeypatch)
    config = _config(form_feed="gs_ff", form_feed_at="start", form_feed_skip_first=False)

    server.handle_job(_png(), config)

    assert seen == [False]
