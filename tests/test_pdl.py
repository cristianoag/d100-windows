from __future__ import annotations

import struct

import pytest
from PIL import Image

from d100 import pdl
from d100.config import ImageConfig
from d100.raster import image_to_raster

PWG_HEADER_SIZE = 1796


def _pwg_header(width: int, height: int, bpp: int, bytes_per_line: int, color_space: int) -> bytes:
    blob = bytearray(PWG_HEADER_SIZE)
    struct.pack_into(">I", blob, 276, 200)              # HWResolution X
    struct.pack_into(">I", blob, 280, 200)              # HWResolution Y
    struct.pack_into(">I", blob, 372, width)            # cupsWidth
    struct.pack_into(">I", blob, 376, height)           # cupsHeight
    struct.pack_into(">I", blob, 384, min(bpp, 8))      # cupsBitsPerColor
    struct.pack_into(">I", blob, 388, bpp)              # cupsBitsPerPixel
    struct.pack_into(">I", blob, 392, bytes_per_line)   # cupsBytesPerLine
    struct.pack_into(">I", blob, 400, color_space)      # cupsColorSpace
    return bytes(blob)


def _encode_lines(lines: list[bytes], bytes_per_pixel: int) -> bytes:
    """Minimal PWG raster line encoder: one line group per line, literals only."""
    out = bytearray()
    for line in lines:
        out.append(0)  # repeat count 0 -> line appears once
        pixels = [line[i : i + bytes_per_pixel] for i in range(0, len(line), bytes_per_pixel)]
        index = 0
        while index < len(pixels):
            run = pixels[index : index + 128]
            out.append(257 - len(run))
            for pixel in run:
                out += pixel
            index += len(run)
    return bytes(out)


def test_sniff_detects_formats():
    assert pdl.sniff(b"RaS2" + b"\x00" * 32) == "pwg"
    assert pdl.sniff(b"%PDF-1.7\n") == "pdf"
    assert pdl.sniff(b"%!PS-Adobe-3.0\n") == "ps"
    assert pdl.sniff(b"\x89PNG\r\n\x1a\n") == "image"
    assert pdl.sniff(b"hello world") == "unknown"


def test_decode_pwg_1bit_black():
    width, height = 16, 4
    bytes_per_line = 2
    # colour space 3 (K): a set bit means black.
    lines = [b"\xf0\x0f"] * height
    data = b"RaS2" + _pwg_header(width, height, 1, bytes_per_line, 3) + _encode_lines(lines, 1)

    pages = list(pdl.decode_pwg(data))
    assert len(pages) == 1
    page = pages[0]
    assert page.size == (width, height)
    row = list(page.crop((0, 0, width, 1)).tobytes())
    assert row[:4] == [0, 0, 0, 0]        # leading bits set -> black
    assert row[4:8] == [255, 255, 255, 255]


def test_decode_pwg_8bit_gray():
    width, height = 8, 2
    lines = [bytes(range(0, 256, 32))] * height
    data = b"RaS2" + _pwg_header(width, height, 8, width, 18) + _encode_lines(lines, 1)

    page = next(pdl.decode_pwg(data))
    assert page.size == (width, height)
    assert list(page.tobytes())[:8] == list(range(0, 256, 32))


def test_decode_pwg_multiple_pages():
    header = _pwg_header(8, 1, 8, 8, 18)
    body = _encode_lines([bytes([255] * 8)], 1)
    data = b"RaS2" + header + body + header + body
    assert len(list(pdl.decode_pwg(data))) == 2


def test_decode_pwg_rejects_foreign_data():
    with pytest.raises(pdl.UnsupportedFormat):
        list(pdl.decode_pwg(b"%PDF-1.7"))


def test_decode_text_produces_a_page():
    pages = list(pdl.decode_text(b"hello\nworld\n", target_width=384))
    assert len(pages) == 1
    assert pages[0].width == 384
    assert pages[0].height > 0


def test_image_to_raster_dimensions_and_polarity():
    image = Image.new("L", (100, 50), 255)
    image.paste(0, (0, 0, 50, 50))
    cfg = ImageConfig(dither="threshold", trim_margins=False)
    raster = image_to_raster(image, 384, cfg)

    assert raster.width == 384
    assert raster.height == 192
    assert len(raster.pixels) == raster.width * raster.height
    row = raster.row(10)
    assert row[10] == 1     # black half burns
    assert row[-10] == 0    # white half does not


def test_image_to_raster_requires_byte_aligned_width():
    with pytest.raises(ValueError):
        image_to_raster(Image.new("L", (10, 10), 255), 100, ImageConfig())
