"""Identify which command language a printer actually speaks.

Bluetooth thermal printers sold under the same model name often speak entirely
different languages. Rather than guess, this module sends one small labelled
test job per candidate dialect. Whichever one produces output on paper is the
language your unit understands.

Most dialects can print their own name, so the label tells you the answer
directly. The binary ones print a solid bar of a distinctive height instead.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

from .protocol import ProtocolSettings, build_job


@dataclass(frozen=True)
class Dialect:
    key: str
    name: str
    marker: str
    build: Callable[[int, int], bytes]

    def payload(self, width_dots: int, dpi: int) -> bytes:
        return self.build(width_dots, dpi)


def _crlf(*lines: str) -> bytes:
    return ("\r\n".join(lines) + "\r\n").encode("ascii", "replace")


# --------------------------------------------------------------------------- #
# Text based dialects - these can print their own name
# --------------------------------------------------------------------------- #

def _plain_text(width_dots: int, dpi: int) -> bytes:
    _ = width_dots, dpi
    return _crlf("", "1 PLAIN TEXT", "=============", "", "", "")


def _escpos_text(width_dots: int, dpi: int) -> bytes:
    _ = width_dots, dpi
    return b"\x1b\x40" + _crlf("2 ESC/POS TEXT", "==============") + b"\x1b\x64\x04"


def _escpos_raster(width_dots: int, dpi: int) -> bytes:
    _ = dpi
    width_bytes = width_dots // 8
    height = 64
    header = (
        b"\x1b\x40"
        + b"\x1d\x76\x30\x00"
        + width_bytes.to_bytes(2, "little")
        + height.to_bytes(2, "little")
    )
    return header + b"\xff" * (width_bytes * height) + b"\x1b\x64\x04"


def _escpos_bitimage(width_dots: int, dpi: int) -> bytes:
    """ESC * m nL nH - the older 24-dot bit image command."""
    _ = dpi
    out = bytearray(b"\x1b\x40\x1b\x33\x18")  # ESC @ , ESC 3 24 (line spacing)
    for _band in range(3):
        out += b"\x1b\x2a\x21" + width_dots.to_bytes(2, "little")
        out += b"\xff" * (width_dots * 3)
        out += b"\x0a"
    out += b"\x1b\x32\x1b\x64\x04"
    return bytes(out)


def _tspl(width_dots: int, dpi: int) -> bytes:
    width_mm = round(width_dots / dpi * 25.4)
    return _crlf(
        f"SIZE {width_mm} mm,40 mm",
        "GAP 2 mm,0 mm",
        "DENSITY 10",
        "SPEED 4",
        "DIRECTION 1",
        "CLS",
        'TEXT 24,24,"4",0,1,1,"5 TSPL"',
        f"BAR 24,96,{max(8, width_dots - 48)},48",
        "PRINT 1,1",
    )


def _zpl(width_dots: int, dpi: int) -> bytes:
    _ = dpi
    bar = max(8, width_dots - 48)
    return _crlf(
        "^XA",
        f"^PW{width_dots}",
        "^FO24,24^A0N,60,60^FD6 ZPL^FS",
        f"^FO24,110^GB{bar},48,48^FS",
        "^XZ",
    )


def _cpcl(width_dots: int, dpi: int) -> bytes:
    bar = max(8, width_dots - 48)
    return _crlf(
        f"! 0 {dpi} {dpi} 220 1",
        f"PW {width_dots}",
        "TEXT 4 0 24 24 7 CPCL",
        f"LINE 24 110 {bar} 110 48",
        "FORM",
        "PRINT",
    )


def _epl(width_dots: int, dpi: int) -> bytes:
    _ = dpi
    bar = max(8, width_dots - 48)
    return _crlf(
        "N",
        'A24,24,0,4,1,1,N,"8 EPL"',
        f"LO24,110,{bar},48",
        "P1",
    )


# --------------------------------------------------------------------------- #
# The 51 78 packet dialect this project implements
# --------------------------------------------------------------------------- #

def _tiny(prefix: str, encoding: str) -> Callable[[int, int], bytes]:
    def build(width_dots: int, dpi: int) -> bytes:
        settings = ProtocolSettings(
            blackening=5,
            energy=12000,
            encoding=encoding,
            packet_prefix=prefix,
            dpi=dpi,
        )
        rows = [b"\x01" * width_dots] * 64
        return build_job(rows, width_dots, settings)

    return build


DIALECTS: tuple[Dialect, ...] = (
    Dialect("plain", "Plain ASCII text", "prints '1 PLAIN TEXT'", _plain_text),
    Dialect("escpos-text", "ESC/POS text", "prints '2 ESC/POS TEXT'", _escpos_text),
    Dialect("escpos-raster", "ESC/POS raster (GS v 0)", "solid bar, 64 rows", _escpos_raster),
    Dialect("escpos-bitimage", "ESC/POS bit image (ESC *)", "solid bar, 72 rows", _escpos_bitimage),
    Dialect("tspl", "TSPL / TSPL2", "prints '5 TSPL'", _tspl),
    Dialect("zpl", "ZPL II", "prints '6 ZPL'", _zpl),
    Dialect("cpcl", "CPCL", "prints '7 CPCL'", _cpcl),
    Dialect("epl", "EPL2", "prints '8 EPL'", _epl),
    Dialect("tiny-raw", "51 78 packets, raw lines", "solid bar, 64 rows", _tiny("5178", "raw")),
    Dialect("tiny-rle", "51 78 packets, RLE lines", "solid bar, 64 rows", _tiny("5178", "rle")),
    Dialect(
        "tiny-prefixed",
        "12 51 78 packets, raw lines",
        "solid bar, 64 rows",
        _tiny("125178", "raw"),
    ),
)

DIALECTS_BY_KEY = {dialect.key: dialect for dialect in DIALECTS}
