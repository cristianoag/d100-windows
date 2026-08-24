"""Protocol tests.

The golden byte strings were produced with the reference implementation from
https://github.com/Dejniel/TiMini-Print using the ``d100`` printer profile.
"""

from __future__ import annotations

from d100.protocol import (
    PacketDecoder,
    ProtocolSettings,
    blackening_cmd,
    build_job,
    crc8,
    device_state_cmd,
    encode_rows,
    energy_cmd,
    feed_cmd,
    make_packet,
    pack_line,
    print_mode_cmd,
    rle_encode_line,
    speed_cmd,
)


def test_crc8_matches_reference():
    assert crc8(b"\x33") == 0x99
    assert crc8(b"\x00") == 0x00
    assert crc8(b"\x88\x13") == 0x67
    assert crc8(b"\x0a") == 0x36
    assert crc8(b"\x30\x00") == 0xF9


def test_packet_framing():
    assert make_packet(0xA4, b"\x33").hex() == "5178a40001003399ff"
    assert blackening_cmd(3).hex() == "5178a40001003399ff"
    assert energy_cmd(5000).hex() == "5178af000200881367ff"
    assert energy_cmd(0) == b""
    assert print_mode_cmd(False).hex() == "5178be0001000000ff"
    assert speed_cmd(10).hex() == "5178bd0001000a36ff"
    assert feed_cmd(0x30).hex() == "5178a10002003000f9ff"
    assert device_state_cmd().hex() == "5178a30001000000ff"


def test_blackening_is_clamped():
    assert blackening_cmd(0) == blackening_cmd(1)
    assert blackening_cmd(9) == blackening_cmd(5)


def test_pack_line_is_lsb_first():
    line = bytes([1, 1, 0, 0, 1, 1, 0, 0])
    assert pack_line(line, lsb_first=True) == b"\x33"
    assert pack_line(line, lsb_first=False) == b"\xcc"


def test_rle_encoding():
    assert rle_encode_line(bytes(16)) == b"\x10"
    assert rle_encode_line(bytes([1] * 16)) == b"\x90"
    assert rle_encode_line(bytes([1, 1, 0, 0])) == b"\x82\x02"
    # Runs longer than 127 are split.
    assert rle_encode_line(bytes(200)) == b"\x7f\x49"


def _pattern(width: int, height: int) -> list[bytes]:
    rows = []
    for y in range(height):
        rows.append(bytes(1 if (x // 2 + y) % 2 == 0 else 0 for x in range(width)))
    return rows


REFERENCE_SETTINGS = ProtocolSettings(
    blackening=3,
    energy=5000,
    speed=10,
    feed_padding=0,
    post_print_feed_count=2,
    text_mode=False,
    encoding="rle",
    lsb_first=True,
    dpi=200,
)

# TiMini-Print, profile "d100", 16x4 checkerboard, feed_padding 0.
GOLDEN_PATTERN = (
    "5178a40001003399ff5178af000200881367ff5178be0001000000ff5178bd0001000a36ff"
    "5178a200020033335fff5178a2000200cccc7bff5178a200020033335fff5178a2000200cccc7bff"
    "5178bd0001000000ff5178a10002003000f9ff5178a10002003000f9ff5178bd0001000000ff"
    "5178a30001000000ff"
)

# Same job with an all-white bitmap: every line compresses to one RLE byte.
GOLDEN_WHITE = (
    "5178a40001003399ff5178af000200881367ff5178be0001000000ff5178bd0001000a36ff"
    "5178bf0001001070ff5178bf0001001070ff5178bf0001001070ff5178bf0001001070ff"
    "5178bd0001000000ff5178a10002003000f9ff5178a10002003000f9ff5178bd0001000000ff"
    "5178a30001000000ff"
)


def test_job_matches_reference_pattern():
    job = build_job(_pattern(16, 4), 16, REFERENCE_SETTINGS)
    assert job.hex() == GOLDEN_PATTERN


def test_job_matches_reference_white_page():
    rows = [bytes(16)] * 4
    job = build_job(rows, 16, REFERENCE_SETTINGS)
    assert job.hex() == GOLDEN_WHITE


def test_raw_encoding_never_uses_rle_opcode():
    settings = ProtocolSettings(encoding="raw", feed_padding=0)
    job = build_job([bytes(16)], 16, settings)
    assert "5178bf" not in job.hex()
    assert "5178a2" in job.hex()


def test_invert_bits_flips_the_line_payload():
    row = bytes([1] * 16)
    normal = ProtocolSettings(encoding="raw")
    inverted = ProtocolSettings(encoding="raw", invert_bits=True)
    assert b"".join(encode_rows([row], 16, normal)) == make_packet(0xA2, b"\xff\xff")
    assert b"".join(encode_rows([row], 16, inverted)) == make_packet(0xA2, b"\x00\x00")


def test_invert_bits_also_flips_rle_runs():
    row = bytes(16)
    inverted = ProtocolSettings(encoding="rle", invert_bits=True)
    assert b"".join(encode_rows([row], 16, inverted)) == make_packet(0xBF, b"\x90")


def test_decoder_reassembles_fragmented_packets():
    decoder = PacketDecoder()
    packet = bytes.fromhex("5178ae0101001070ff")
    assert decoder.feed(packet[:3]) == []
    packets = decoder.feed(packet[3:])
    assert len(packets) == 1
    assert packets[0].opcode == 0xAE
    assert packets[0].flags == 1
    assert packets[0].payload == b"\x10"


def test_decoder_skips_garbage():
    decoder = PacketDecoder()
    packets = decoder.feed(b"\x00\x01\x02" + bytes.fromhex("5178ae0101000000ff"))
    assert len(packets) == 1
    assert packets[0].payload == b"\x00"
