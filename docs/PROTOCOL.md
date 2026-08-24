# D100 wire protocol

The D100 uses the packet dialect that
[TiMini-Print](https://github.com/Dejniel/TiMini-Print) calls the **tiny**
family, over Bluetooth Classic SPP. All values below are verified against that
implementation; `tests/test_protocol.py` compares this repo's output byte for
byte with reference captures.

## Link layer

| Property | Value |
|---|---|
| Profile | Bluetooth Classic **SPP** (RFCOMM) |
| Baud rate | 115200 (the virtual COM port ignores it, but pyserial requires one) |
| Flow control | Application level, see [Flow control](#flow-control) |
| Write pacing | 180 bytes, then a 4 ms pause |

The printer has a very small receive buffer and no link-level backpressure.
Writing faster than the head can print silently corrupts output.

## Packet framing

```
┌──────┬──────┬───────┬───────┬─────────┬─────────┬───────────┬───────┬──────┐
│ 0x51 │ 0x78 │  cmd  │ flags │ len_lo  │ len_hi  │  payload  │ crc8  │ 0xFF │
└──────┴──────┴───────┴───────┴─────────┴─────────┴───────────┴───────┴──────┘
   0      1       2       3        4         5      6 .. 6+n    6+n    7+n
```

| Field | Size | Description |
|---|---|---|
| prefix | 2 | Always `51 78` |
| cmd | 1 | Opcode, see below |
| flags | 1 | `0x00` host → printer, `0x01` printer → host |
| len | 2 | Payload length, **little endian** |
| payload | n | Command arguments |
| crc8 | 1 | CRC-8 of the *payload only* |
| terminator | 1 | Always `0xFF` |

### CRC-8

Standard CRC-8/SMBUS:

| Parameter | Value |
|---|---|
| Polynomial | `0x07` |
| Initial value | `0x00` |
| Input reflected | no |
| Output reflected | no |
| Final XOR | `0x00` |

```python
def crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc
```

Check values: `crc8(b"\x33") == 0x99`, `crc8(b"\x88\x13") == 0x67`,
`crc8(b"\x30\x00") == 0xF9`.

## Host → printer commands

| Opcode | Name | Payload | Meaning |
|---|---|---|---|
| `0xA0` | Feed reverse | `u16 dots` (LE) [+ `0x11`] | Retract paper |
| `0xA1` | Feed forward | `u16 dots` (LE) [+ `0x11`] | Advance paper. The optional `0x11` byte asks the printer to stop at the next black mark |
| `0xA2` | Line, raw | `ceil(width/8)` bytes | One bitmap scanline, **LSB first**, bit set = burn |
| `0xA3` | Device state | `0x00` | Status request; also marks the end of a job |
| `0xA4` | Darkness | `0x30 + level` | `level` is 1–5, so `0x31`–`0x35` |
| `0xA6` | Stop print | `0x05` | Abort the current job |
| `0xAF` | Energy | `u16` (LE) | Burn energy, 0–65535 |
| `0xBD` | Speed / feed | `u8` | Motor speed; also used as inter-band pacing and as the trailing feed |
| `0xBE` | Print mode | `0x00` image, `0x01` text | Selects the internal rendering profile |
| `0xBF` | Line, RLE | variable | One run-length encoded scanline |

### Line encoding

The D100 is 864 dots wide at 200 dpi, so a raw line (`0xA2`) is 108 bytes.

**Raw (`0xA2`)** — 8 pixels per byte, **least significant bit is the leftmost
pixel**. A set bit burns a dot.

```
pixels  1 1 0 0 1 1 0 0   ->  0x33
```

**Run-length (`0xBF`)** — a sequence of run bytes:

```
bit 7      : colour, 0 = white, 1 = black
bits 6..0  : run length, 1..127
```

Runs longer than 127 are split across several bytes. A full line is always
encoded, so the run lengths sum to the line width.

```
864 white dots        -> 7F 7F 7F 7F 7F 7F 66      (6 x 127 + 102)
16 black dots         -> 90                        (0x80 | 16)
2 black + 2 white     -> 82 02
```

**Which one is used** — the encoder compresses each line and keeps the RLE
version only if it is not longer than the raw version (`len(rle) <=
ceil(width/8)`). Otherwise the raw `0xA2` packet is sent. Dense dithered
photos therefore fall back to raw lines automatically.

## Printer → host notifications

| Opcode | Flags | Payload | Meaning |
|---|---|---|---|
| `0xAE` | `0x01` | `0x10` | Receive buffer full — stop sending |
| `0xAE` | `0x01` | `0x00` | Buffer drained — resume |

On the wire:

```
51 78 AE 01 01 00 10 70 FF      pause
51 78 AE 01 01 00 00 00 FF      resume
```

`0xA3` also produces a reply, but its payload layout varies between firmware
revisions and is not interpreted here.

### Flow control

```python
if packet.opcode == 0xAE and packet.flags == 1:
    if packet.payload == b"\x10":
        paused = True
    elif packet.payload == b"\x00":
        paused = False
```

The backend checks for these between bursts and blocks while paused (see
`transport.PrinterLink._wait_while_paused`).

## Job structure

A complete single-page job:

```
A4  0x30+darkness                 darkness, e.g. 0x33 for level 3
AF  energy_lo energy_hi           omitted when energy is 0
BE  00|01                         image or text mode
BD  speed
    ── for each scanline ──
BF  <rle>          or   A2  <raw>
BD  speed                         repeated every 200 rows
    ──────────────────────
BD  feed_padding
A1  30 00                         advance 48 dots  (0x48 = 72 dots at 300 dpi)
A1  30 00                         repeated post_print_feed_count times
BD  feed_padding
A3  00                            end of job / status request
```

### Worked example

16 × 4 checkerboard, darkness 3, energy 5000, speed 10, feed padding 0:

```
5178 a4 00 0100 33 99 ff        darkness 3
5178 af 00 0200 8813 67 ff      energy 5000 (0x1388, little endian)
5178 be 00 0100 00 00 ff        image mode
5178 bd 00 0100 0a 36 ff        speed 10
5178 a2 00 0200 3333 5f ff      row 0, raw (RLE would need 8 bytes)
5178 a2 00 0200 cccc 7b ff      row 1
5178 a2 00 0200 3333 5f ff      row 2
5178 a2 00 0200 cccc 7b ff      row 3
5178 bd 00 0100 00 00 ff        feed padding 0
5178 a1 00 0200 3000 f9 ff      advance 48 dots
5178 a1 00 0200 3000 f9 ff      advance 48 dots
5178 bd 00 0100 00 00 ff        feed padding 0
5178 a3 00 0100 00 00 ff        end of job
```

The same job with an all-white bitmap compresses each row to a single byte:

```
5178 bf 00 0100 10 70 ff        16 white dots
```

## Device profile

Values the reference implementation associates with the `d100` model:

| Property | Value |
|---|---|
| Protocol family | `tiny` (prefix `51 78`) |
| Transport | SPP |
| Head resolution | 200 dpi |
| Print width | 864 dots |
| Default image encoding | RLE, 1-bit |
| Bit order | LSB first |
| Stream chunk | 180 bytes every 4 ms |
| Default energy | 5000 (image), 8000 (text) |
| Default speed | 10 |
| Post-print feeds | 2 |
| Supports labels | yes |

## Notes and caveats

* **`0xBD` is overloaded.** It sets the motor speed, paces long images, and
  performs the small trailing feeds at the end of a job. The reference
  implementation uses the same opcode for all three, and so does this one.
* **Darkness is clamped** to 1–5 before `0x30` is added.
* **Energy 0 suppresses the command** entirely rather than sending a zero.
* **A `0x11` suffix on `0xA0`/`0xA1`** enables black-mark detection; the
  backend does not use it because the default D100 media is continuous.
* Other models in the tiny family use variants (`line_eight`, `esc_star`,
  `professional`) with different framing. The D100 uses the plain variant
  documented here.
