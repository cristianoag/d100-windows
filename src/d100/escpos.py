"""ESC/POS raster output.

Most inexpensive Bluetooth thermal printers - including the units sold as
"D100" with the Marklife app - speak ESC/POS rather than a vendor packet
protocol. Two graphics commands are in common use:

``GS v 0`` (raster bit image)
    ``1D 76 30 m xL xH yL yH d1..dk`` where *x* is the row width in **bytes**
    and *y* the band height in **dot rows**. Data is row major, MSB first,
    a set bit burns a dot. This is the preferred path.

``ESC *`` (24-dot column bit image)
    ``1B 2A 21 nL nH d1..dk`` with three bytes per dot column. Older and
    slower, but some firmware only implements this one.

Run ``d100 identify`` to find out which your printer accepts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator

from .protocol import pack_line

ESC = b"\x1b"
GS = b"\x1d"
DC2 = b"\x12"

_FLIP_BITS = bytes.maketrans(b"\x00\x01", b"\x01\x00")


@dataclass(frozen=True)
class EscPosSettings:
    """Tunables for the ESC/POS dialect."""

    mode: str = "raster"          # "raster" (GS v 0) or "bitimage" (ESC *)
    band_rows: int = 128          # dot rows per graphics command
    init: bool = True             # send ESC @ before the job
    density: int = -1             # DC2 # n, -1 leaves the printer default
    set_heating: bool = False     # send ESC 7 heating parameters
    heating_dots: int = 7         # (n + 1) * 8 dots heated simultaneously
    heating_time: int = 80        # heating pulse, units of 10 us
    heating_interval: int = 2     # cooling gap, units of 10 us
    line_spacing: int = -1        # ESC 3 n, -1 leaves the printer default
    feed_lines: int = 4           # ESC d n at the end of a job
    form_feed: str = "none"       # top-of-form command, see FORM_FEEDS
    form_feed_at: str = "end"     # "end" after printing, "start" before it
    form_feed_skip_first: bool = False   # trust the paper position on the first job
    lsb_first: bool = False       # ESC/POS graphics are MSB first
    invert_bits: bool = False     # set when the head burns on 0 rather than 1


# On die-cut media the printer must advance to the next label's leading edge
# after each job, otherwise the next one starts wherever this one stopped and
# drifts across the gap. Which command does that is firmware specific.
FORM_FEEDS = {
    "none": b"",
    "ff": b"\x0c",              # FF - feed to the next gap or black mark
    "gs_ff": b"\x1d\x0c",       # GS FF - print and feed to the mark
    "esc_ff": b"\x1b\x0c",      # ESC FF - print and return to standard mode
}


# --------------------------------------------------------------------------- #
# Individual commands
# --------------------------------------------------------------------------- #

def init_cmd() -> bytes:
    """ESC @ - reset the printer to its power-on state."""
    return ESC + b"\x40"


def feed_lines_cmd(lines: int) -> bytes:
    """ESC d n - feed n lines."""
    return ESC + b"\x64" + bytes([max(0, int(lines)) & 0xFF])


def feed_dots_cmd(dots: int) -> bytes:
    """ESC J n - feed n dot rows."""
    return ESC + b"\x4a" + bytes([max(0, int(dots)) & 0xFF])


def line_spacing_cmd(dots: int) -> bytes:
    """ESC 3 n - set the line spacing to n dot rows."""
    return ESC + b"\x33" + bytes([max(0, int(dots)) & 0xFF])


def default_line_spacing_cmd() -> bytes:
    """ESC 2 - restore the default line spacing."""
    return ESC + b"\x32"


def heating_cmd(dots: int, time: int, interval: int) -> bytes:
    """ESC 7 n1 n2 n3 - heating dots, heating time and heating interval."""
    return ESC + b"\x37" + bytes([dots & 0xFF, time & 0xFF, interval & 0xFF])


def density_cmd(level: int) -> bytes:
    """DC2 # n - print density, supported by most Chinese ESC/POS firmware."""
    return DC2 + b"\x23" + bytes([max(0, int(level)) & 0xFF])


def raster_band_cmd(packed: bytes, width_bytes: int, height: int) -> bytes:
    """GS v 0 - one band of a raster bit image."""
    return (
        GS
        + b"\x76\x30\x00"
        + width_bytes.to_bytes(2, "little")
        + height.to_bytes(2, "little")
        + packed
    )


def bitimage_band_cmd(packed: bytes, columns: int) -> bytes:
    """ESC * 33 - one 24-dot band of a column bit image."""
    return ESC + b"\x2a\x21" + columns.to_bytes(2, "little") + packed


# --------------------------------------------------------------------------- #
# Row encoding
# --------------------------------------------------------------------------- #

def _prepare(row: bytes, cfg: EscPosSettings) -> bytes:
    return row.translate(_FLIP_BITS) if cfg.invert_bits else row


def encode_raster(rows: Iterable[bytes], width: int, cfg: EscPosSettings) -> Iterator[bytes]:
    """Yield GS v 0 commands covering all rows, in bands of ``band_rows``."""
    width_bytes = (width + 7) // 8
    limit = max(1, min(cfg.band_rows, 0xFFFF))
    band = bytearray()
    height = 0
    for row in rows:
        band += pack_line(_prepare(row, cfg), cfg.lsb_first)
        height += 1
        if height >= limit:
            yield raster_band_cmd(bytes(band), width_bytes, height)
            band.clear()
            height = 0
    if height:
        yield raster_band_cmd(bytes(band), width_bytes, height)


def _pack_24dot_band(band: list[bytes], width: int, cfg: EscPosSettings) -> bytes:
    """Pack up to 24 rows into ESC * column format: 3 bytes per dot column."""
    out = bytearray(width * 3)
    for row_index, row in enumerate(band):
        byte_index, bit = divmod(row_index, 8)
        mask = 0x80 >> bit
        for column in range(width):
            if row[column]:
                out[column * 3 + byte_index] |= mask
    return bytes(out)


def encode_bitimage(rows: Iterable[bytes], width: int, cfg: EscPosSettings) -> Iterator[bytes]:
    """Yield ESC * commands covering all rows, in bands of 24 dot rows."""
    band: list[bytes] = []
    for row in rows:
        band.append(_prepare(row, cfg))
        if len(band) == 24:
            yield bitimage_band_cmd(_pack_24dot_band(band, width, cfg), width)
            yield b"\x0a"
            band = []
    if band:
        yield bitimage_band_cmd(_pack_24dot_band(band, width, cfg), width)
        yield b"\x0a"


# --------------------------------------------------------------------------- #
# Job assembly
# --------------------------------------------------------------------------- #

def form_feed_cmd(cfg: EscPosSettings) -> bytes:
    command = FORM_FEEDS.get(cfg.form_feed)
    if command is None:
        raise ValueError(f"unknown ESC/POS form feed: {cfg.form_feed}")
    return command


def job_prologue(cfg: EscPosSettings, position: bool = True, initialize: bool = True) -> Iterator[bytes]:
    # ESC @ makes some label firmware re-calibrate, which ejects a label, so it
    # is sent once per job rather than once per page.
    if cfg.init and initialize:
        yield init_cmd()
    if position and cfg.form_feed_at == "start":
        command = form_feed_cmd(cfg)
        if command:
            yield command
    if cfg.set_heating:
        yield heating_cmd(cfg.heating_dots, cfg.heating_time, cfg.heating_interval)
    if cfg.density >= 0:
        yield density_cmd(cfg.density)
    if cfg.mode == "bitimage":
        yield line_spacing_cmd(24)
    elif cfg.line_spacing >= 0:
        yield line_spacing_cmd(cfg.line_spacing)


def job_epilogue(cfg: EscPosSettings, position: bool = True) -> Iterator[bytes]:
    if cfg.mode == "bitimage":
        yield default_line_spacing_cmd()
    if cfg.feed_lines:
        yield feed_lines_cmd(cfg.feed_lines)
    command = form_feed_cmd(cfg)
    if command and position and cfg.form_feed_at == "end":
        yield command


def uses_labels(cfg: EscPosSettings) -> bool:
    """True when the printer repositions per label, so each page is its own job."""
    return cfg.form_feed != "none"


def encode_rows(rows: Iterable[bytes], width: int, cfg: EscPosSettings) -> Iterator[bytes]:
    if cfg.mode == "bitimage":
        yield from encode_bitimage(rows, width, cfg)
    elif cfg.mode == "raster":
        yield from encode_raster(rows, width, cfg)
    else:
        raise ValueError(f"unknown ESC/POS mode: {cfg.mode}")


def build_job(rows: Iterable[bytes], width: int, cfg: EscPosSettings) -> bytes:
    """Build a complete ESC/POS job for one raster page."""
    out = bytearray()
    for chunk in job_prologue(cfg):
        out += chunk
    for chunk in encode_rows(rows, width, cfg):
        out += chunk
    for chunk in job_epilogue(cfg):
        out += chunk
    return bytes(out)
