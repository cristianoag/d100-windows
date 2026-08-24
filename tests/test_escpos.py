from __future__ import annotations

import pytest

from d100 import escpos
from d100.escpos import EscPosSettings


def test_raster_band_header():
    band = escpos.raster_band_cmd(b"\xff" * 6, width_bytes=2, height=3)
    assert band[:4] == b"\x1d\x76\x30\x00"
    assert band[4:6] == b"\x02\x00"   # width in bytes, little endian
    assert band[6:8] == b"\x03\x00"   # height in dot rows
    assert band[8:] == b"\xff" * 6


def test_raster_encoding_is_msb_first():
    cfg = EscPosSettings()
    row = bytes([1, 1, 0, 0, 1, 1, 0, 0])
    band = b"".join(escpos.encode_raster([row], 8, cfg))
    assert band[-1:] == b"\xcc"       # MSB first, not 0x33


def test_raster_splits_into_bands():
    cfg = EscPosSettings(band_rows=2)
    rows = [bytes(8)] * 5
    bands = list(escpos.encode_raster(rows, 8, cfg))
    assert [band[6] for band in bands] == [2, 2, 1]


def test_invert_bits_flips_the_raster():
    row = bytes([1] * 8)
    normal = b"".join(escpos.encode_raster([row], 8, EscPosSettings()))
    inverted = b"".join(escpos.encode_raster([row], 8, EscPosSettings(invert_bits=True)))
    assert normal[-1:] == b"\xff"
    assert inverted[-1:] == b"\x00"


def test_bitimage_packs_three_bytes_per_column():
    cfg = EscPosSettings(mode="bitimage")
    rows = [bytes([1] * 8)] * 3
    out = b"".join(escpos.encode_bitimage(rows, 8, cfg))
    assert out[:3] == b"\x1b\x2a\x21"
    assert out[3:5] == b"\x08\x00"    # 8 dot columns
    body = out[5:-1]
    assert len(body) == 8 * 3
    assert body[:3] == b"\xe0\x00\x00"  # rows 0,1,2 set in the first byte
    assert out[-1:] == b"\x0a"


def test_job_has_init_and_feed():
    cfg = EscPosSettings(feed_lines=4)
    job = escpos.build_job([bytes(8)], 8, cfg)
    assert job.startswith(b"\x1b\x40")
    assert job.endswith(b"\x1b\x64\x04")


def test_form_feed_is_appended_last():
    assert escpos.build_job([bytes(8)], 8, EscPosSettings(feed_lines=0)).endswith(b"\x00")
    assert escpos.build_job([bytes(8)], 8, EscPosSettings(feed_lines=0, form_feed="ff")).endswith(b"\x0c")
    assert escpos.build_job([bytes(8)], 8, EscPosSettings(feed_lines=0, form_feed="gs_ff")).endswith(b"\x1d\x0c")
    assert escpos.build_job([bytes(8)], 8, EscPosSettings(feed_lines=0, form_feed="esc_ff")).endswith(b"\x1b\x0c")


def test_form_feed_at_start_runs_before_the_raster():
    cfg = EscPosSettings(feed_lines=0, form_feed="gs_ff", form_feed_at="start")
    job = escpos.build_job([bytes(8)], 8, cfg)
    assert job.startswith(b"\x1b\x40\x1d\x0c")   # init, then position
    assert not job.endswith(b"\x1d\x0c")         # nothing fed afterwards


def test_unknown_form_feed_is_rejected():
    with pytest.raises(ValueError):
        escpos.build_job([bytes(8)], 8, EscPosSettings(form_feed="nope"))


def test_optional_commands_are_omitted_by_default():
    job = escpos.build_job([bytes(8)], 8, EscPosSettings())
    assert b"\x1b\x37" not in job     # ESC 7 heating
    assert b"\x12\x23" not in job     # DC2 # density


def test_heating_and_density_are_emitted_when_requested():
    cfg = EscPosSettings(set_heating=True, heating_dots=7, heating_time=80, heating_interval=2, density=4)
    job = escpos.build_job([bytes(8)], 8, cfg)
    assert b"\x1b\x37\x07\x50\x02" in job
    assert b"\x12\x23\x04" in job


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        list(escpos.encode_rows([bytes(8)], 8, EscPosSettings(mode="nope")))
