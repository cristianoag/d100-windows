"""Wire protocol for D100 thermal printers ("tiny" command dialect).

Every command is framed as::

    51 78 <cmd> <flags> <len_lo> <len_hi> <payload...> <crc8> FF

``crc8`` is CRC-8/SMBUS (polynomial 0x07, init 0x00, no reflection, no final
XOR) computed over the payload only. ``flags`` is 0x00 for host -> printer
packets; the printer answers with flags 0x01.

See docs/PROTOCOL.md for the full command reference.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import groupby
from typing import Iterable, Iterator, Sequence

PACKET_PREFIX = b"\x51\x78"
PACKET_TERMINATOR = 0xFF

# Host -> printer opcodes
CMD_FEED_REVERSE = 0xA0
CMD_FEED_FORWARD = 0xA1
CMD_LINE_RAW = 0xA2
CMD_DEVICE_STATE = 0xA3
CMD_BLACKENING = 0xA4
CMD_STOP_PRINT = 0xA6
CMD_ENERGY = 0xAF
CMD_SPEED = 0xBD
CMD_PRINT_MODE = 0xBE
CMD_LINE_RLE = 0xBF

# Printer -> host opcodes
NOTIFY_BUFFER_FLOW = 0xAE

FLOW_PAUSE = b"\x10"
FLOW_RESUME = b"\x00"

_CRC8_TABLE = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = ((_c << 1) ^ 0x07) & 0xFF if _c & 0x80 else (_c << 1) & 0xFF
    _CRC8_TABLE.append(_c)
_CRC8_TABLE = tuple(_CRC8_TABLE)


def crc8(data: bytes) -> int:
    """CRC-8/SMBUS over ``data`` (poly 0x07, init 0x00)."""
    value = 0
    for byte in data:
        value = _CRC8_TABLE[value ^ byte]
    return value


def make_packet(cmd: int, payload: bytes = b"", prefix: bytes = PACKET_PREFIX) -> bytes:
    """Frame ``payload`` as a printer command packet."""
    length = len(payload)
    if length > 0xFFFF:
        raise ValueError("payload too large for a single packet")
    header = prefix + bytes([cmd & 0xFF, 0x00, length & 0xFF, (length >> 8) & 0xFF])
    return header + payload + bytes([crc8(payload), PACKET_TERMINATOR])


# --------------------------------------------------------------------------- #
# Individual commands
# --------------------------------------------------------------------------- #

def blackening_cmd(level: int, prefix: bytes = PACKET_PREFIX) -> bytes:
    """Heat/darkness level, 1 (lightest) .. 5 (darkest)."""
    level = max(1, min(5, int(level)))
    return make_packet(CMD_BLACKENING, bytes([0x30 + level]), prefix)


def energy_cmd(energy: int, prefix: bytes = PACKET_PREFIX) -> bytes:
    """Burn energy as an unsigned 16-bit little-endian value. 0 disables the command."""
    energy = int(energy)
    if energy <= 0:
        return b""
    return make_packet(CMD_ENERGY, min(energy, 0xFFFF).to_bytes(2, "little"), prefix)


def print_mode_cmd(is_text: bool, prefix: bytes = PACKET_PREFIX) -> bytes:
    """Select text (1) or image (0) rendering mode inside the printer."""
    return make_packet(CMD_PRINT_MODE, bytes([1 if is_text else 0]), prefix)


def speed_cmd(speed: int, prefix: bytes = PACKET_PREFIX) -> bytes:
    """Line feed / motor speed. Also used as an inter-band pacing command."""
    return make_packet(CMD_SPEED, bytes([int(speed) & 0xFF]), prefix)


def feed_cmd(dots: int, check_black_mark: bool = False, prefix: bytes = PACKET_PREFIX) -> bytes:
    """Advance (positive) or retract (negative) the paper by ``dots`` dot rows."""
    dots = int(dots)
    cmd = CMD_FEED_REVERSE if dots < 0 else CMD_FEED_FORWARD
    payload = abs(dots).to_bytes(2, "little")
    if check_black_mark:
        payload += b"\x11"
    return make_packet(cmd, payload, prefix)


def device_state_cmd(prefix: bytes = PACKET_PREFIX) -> bytes:
    """Ask the printer for its status. Also acts as an end-of-job marker."""
    return make_packet(CMD_DEVICE_STATE, b"\x00", prefix)


def stop_print_cmd(prefix: bytes = PACKET_PREFIX) -> bytes:
    """Abort the job currently being rendered."""
    return make_packet(CMD_STOP_PRINT, b"\x05", prefix)


# --------------------------------------------------------------------------- #
# Line encoding
# --------------------------------------------------------------------------- #

_ASCII_BITS = bytes.maketrans(b"\x00\x01", b"01")
_REVERSE_BITS = bytes(int(format(i, "08b")[::-1], 2) for i in range(256))


def rle_encode_line(line: Sequence[int]) -> bytes:
    """Run-length encode one 1-bit line.

    Each output byte is ``(colour << 7) | run_length`` with a run length of
    1..127; colour 1 means black. Longer runs are split across several bytes.
    """
    out = bytearray()
    for value, group in groupby(line):
        count = sum(1 for _ in group)
        bit = 0x80 if value else 0x00
        while count > 127:
            out.append(bit | 127)
            count -= 127
        if count:
            out.append(bit | count)
    return bytes(out)


def pack_line(line: bytes, lsb_first: bool = True) -> bytes:
    """Pack a row of 0/1 bytes into a bitmap row (1 = black dot)."""
    if not line:
        return b""
    if len(line) % 8:
        line = bytes(line) + b"\x00" * (8 - len(line) % 8)
    packed = int(bytes(line).translate(_ASCII_BITS), 2).to_bytes(len(line) // 8, "big")
    return packed.translate(_REVERSE_BITS) if lsb_first else packed


# --------------------------------------------------------------------------- #
# Job assembly
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class ProtocolSettings:
    """Tunables that map onto the printer's protocol level parameters."""

    blackening: int = 3
    energy: int = 5000
    speed: int = 10
    feed_padding: int = 12
    post_print_feed_count: int = 2
    text_mode: bool = False
    encoding: str = "rle"          # "rle" or "raw"
    lsb_first: bool = True
    invert_bits: bool = False      # set when the head burns on 0 rather than 1
    packet_prefix: str = "5178"    # hex; some units in this family use "125178"
    dpi: int = 200
    speed_refresh_rows: int = 200

    @property
    def prefix(self) -> bytes:
        return bytes.fromhex(self.packet_prefix)


_FLIP_BITS = bytes.maketrans(b"\x00\x01", b"\x01\x00")


def encode_rows(rows: Iterable[bytes], width: int, settings: ProtocolSettings) -> Iterator[bytes]:
    """Yield one packet per raster row (plus periodic pacing commands)."""
    width_bytes = (width + 7) // 8
    use_rle = settings.encoding == "rle"
    prefix = settings.prefix
    pacing = speed_cmd(settings.speed, prefix)
    for index, row in enumerate(rows, start=1):
        if settings.invert_bits:
            row = row.translate(_FLIP_BITS)
        if use_rle:
            rle = rle_encode_line(row)
            if len(rle) <= width_bytes:
                yield make_packet(CMD_LINE_RLE, rle, prefix)
            else:
                yield make_packet(CMD_LINE_RAW, pack_line(row, settings.lsb_first), prefix)
        else:
            yield make_packet(CMD_LINE_RAW, pack_line(row, settings.lsb_first), prefix)
        if settings.speed_refresh_rows and index % settings.speed_refresh_rows == 0:
            yield pacing


def build_job(rows: Iterable[bytes], width: int, settings: ProtocolSettings) -> bytes:
    """Build a complete print job for one raster page.

    ``rows`` is an iterable of rows, each a ``bytes`` of ``width`` values where
    1 means "burn this dot".
    """
    prefix = settings.prefix
    out = bytearray()
    out += blackening_cmd(settings.blackening, prefix)
    out += energy_cmd(settings.energy, prefix)
    out += print_mode_cmd(settings.text_mode, prefix)
    out += speed_cmd(settings.speed, prefix)
    for packet in encode_rows(rows, width, settings):
        out += packet
    out += speed_cmd(settings.feed_padding, prefix)
    gap = 0x48 if settings.dpi == 300 else 0x30
    for _ in range(max(0, settings.post_print_feed_count)):
        out += feed_cmd(gap, prefix=prefix)
    out += speed_cmd(settings.feed_padding, prefix)
    out += device_state_cmd(prefix)
    return bytes(out)


# --------------------------------------------------------------------------- #
# Reply decoding
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Packet:
    raw: bytes
    opcode: int
    flags: int
    payload: bytes


class PacketDecoder:
    """Reassemble printer -> host packets from a byte stream."""

    _HEADER = len(PACKET_PREFIX) + 4

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[Packet]:
        self._buffer.extend(data)
        packets: list[Packet] = []
        while self._buffer:
            marker = self._buffer.find(PACKET_PREFIX)
            if marker < 0:
                keep = 1 if self._buffer[-1:] == PACKET_PREFIX[:1] else 0
                del self._buffer[: len(self._buffer) - keep]
                break
            if marker:
                del self._buffer[:marker]
            if len(self._buffer) < self._HEADER:
                break
            length = int.from_bytes(self._buffer[4:6], "little")
            total = self._HEADER + length + 2
            if len(self._buffer) < total:
                break
            raw = bytes(self._buffer[:total])
            payload = raw[self._HEADER : self._HEADER + length]
            if raw[-1] != PACKET_TERMINATOR or crc8(payload) != raw[-2]:
                del self._buffer[0]
                continue
            packets.append(Packet(raw=raw, opcode=raw[2], flags=raw[3], payload=payload))
            del self._buffer[:total]
        return packets
