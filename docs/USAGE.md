# Using the printer

## Printing from applications

Once the backend is running (`d100 serve` or the scheduled task), **D100
Thermal** behaves like any other printer. Print from Word, Edge, Notepad,
Excel, a PDF viewer — anything.

Two settings matter for good results:

**Paper size.** Register a size that matches your labels once (see
[Fixed-size labels](#fixed-size-labels) below), then select it in *Printing
preferences*. Without it Windows lays the document out for A4 and the backend
scales the whole page down to the print width.

**Margins.** Set them to zero in the application. The backend trims white
borders anyway (`image.trim_margins`), but zero margins give a predictable
result.

## Fixed-size labels

If you always print the same die-cut label, pin the geometry so every label
comes out identical and stays in register with the next one.

### 1. Give Windows a matching page size

The in-box **PWG Raster class driver only offers Letter and A4**, and it ignores
custom server forms. Check what your queue offers:

```powershell
.\scripts\Set-D100PageSize.ps1
```

For label sizes, rebind the queue to **Microsoft Print To PDF** — it has 34
sizes built in, including `NorthAmerica4x6` (101.6 × 152.4 mm, the same 1:1.5
aspect as a 100 × 150 mm label):

```powershell
.\scripts\Install-D100Printer.ps1 -DriverName 'Microsoft Print To PDF'   # elevated
.\scripts\Set-D100PageSize.ps1 -PageSize NorthAmerica4x6
```

Useful sizes that driver offers:

| Page size | Millimetres | Good for |
|---|---|---|
| `NorthAmerica4x6` | 101.6 × 152.4 | 100 × 150 shipping labels |
| `JapanHagakiPostcard` | 100 × 148 | 100 × 150, near exact |
| `ISOA6` | 105 × 148 | A6 labels |
| `NorthAmerica5x7` | 127 × 177.8 | larger labels |
| `CreditCard` | 54 × 86 | small tags |

### 2. Match the backend to it

```powershell
d100 media 100x150
```

This converts the size to dots at your configured resolution and prints the
exact settings to use. For 100 × 150 mm at 203 dpi:

```toml
[printer]
width_px = 800          # 100 mm at 203 dpi, rounded to a multiple of 8
dpi = 203

[image]
page_height_px = 1199   # every page is padded or cropped to exactly this
trim_margins = false    # keep the document's own layout
align = "left"

[escpos]
feed_lines = 0          # no extra feed, so labels stay in register
```

`page_height_px` is the key setting: each page is padded with white or cropped
so the label pitch never drifts, however long the document happens to be.

### If you are stuck with A4 or Letter

Leave `trim_margins = true` and `page_height_px = 0`. The backend crops the
white border away and scales the remaining content to the full label width, so
artwork still fills the label — you just lose exact page positioning.

### Checking the resolution

Nearly every ESC/POS head is 203 dpi (8 dots per mm), but confirm it rather
than assume:

```powershell
d100 probe --widths 800
```

Measure the printed block. Exactly 100 mm means 203 dpi is right; wider means
the real resolution is lower, so reduce `printer.dpi` and re-run `d100 media`.

## Printing from the command line

```powershell
d100 print report.pdf
d100 print logo.png
d100 print notes.txt
d100 print label.bmp --dither threshold      # crisp text and barcodes
d100 print photo.jpg --blackening 5          # darker
d100 print sheet.pdf --rotate 90             # landscape labels
```

Check the result before wasting paper:

```powershell
d100 print report.pdf --preview .\out        # writes page-001.png, ...
d100 print report.pdf --dry-run              # sizes only, sends nothing
```

## Command reference

| Command | Purpose |
|---|---|
| `d100 ports` | List COM ports and show which one will be used |
| `d100 config` | Print the effective configuration and where it came from |
| `d100 serve` | Run the print backend on `127.0.0.1:9100` |
| `d100 print FILE` | Print a PDF, image, text file or spool capture |
| `d100 selftest` | Print a built-in test pattern (`--solid` for a plain black block) |
| `d100 identify` | Find out which command language the printer speaks |
| `d100 media SIZE` | Work out the settings for a label size, e.g. `100x150` |
| `d100 probe` | Print solid blocks while sweeping width, darkness or energy |
| `d100 feed DOTS` | Advance (or retract, with a negative value) the paper |
| `d100 stop` | Abort the job currently printing |
| `d100 status` | Send a status query and show any reply |
| `d100 decode FILE` | Inspect a captured spool file, optionally exporting PNGs |

Global options: `--config PATH`, `--port COM7`, `--verbose`.

### Protocol options

`print`, `selftest` and `probe` all accept these:

| Option | Effect |
|---|---|
| `--blackening 1-5` | Head darkness |
| `--energy N` | Burn energy, 0–65535 |
| `--speed N` | Motor speed |
| `--encoding rle\|raw` | Line encoding |
| `--msb-first` | Send raw lines most significant bit first |
| `--invert-bits` | The head burns on `0` rather than `1` |
| `--text-mode` | Tell the printer it is receiving text |

### `identify`

Printers sold as "D100" are not all the same device and do not all speak the
same language. Run this first if nothing prints at all:

```powershell
d100 identify
```

It sends one small labelled test job per candidate language. Most of them print
their own name, so the paper tells you the answer:

| # | Dialect | What appears |
|---|---|---|
| 1 | Plain ASCII | `1 PLAIN TEXT` |
| 2 | ESC/POS text | `2 ESC/POS TEXT` |
| 3 | ESC/POS raster (`GS v 0`) | solid bar |
| 4 | ESC/POS bit image (`ESC *`) | solid bar |
| 5 | TSPL / TSPL2 | `5 TSPL` |
| 6 | ZPL II | `6 ZPL` |
| 7 | CPCL | `7 CPCL` |
| 8 | EPL2 | `8 EPL` |
| 9-11 | `51 78` packets (this project's dialect) | solid bar |

```powershell
d100 identify --only tspl zpl cpcl     # retry a subset
d100 identify --skip escpos-bitimage   # skip the slow ones
```

### `probe`

Use it when nothing prints, or to discover your printer's real head width:

```powershell
d100 probe --encoding raw                  # blocks at 96, 192, 384, 576, 832, 864 dots
d100 probe --encoding raw --widths 384 576 # only these widths
d100 probe --encoding raw --polarity       # does the head burn on 1 or on 0?
d100 probe --encoding raw --energy-sweep   # 2000, 5000, 8000, 12000, 20000
d100 probe --encoding raw --darkness       # levels 1 to 5
```

The widest block that prints, and its physical width, tells you what to put in
`printer.width_px`. See
[TROUBLESHOOTING.md](TROUBLESHOOTING.md#the-paper-feeds-but-comes-out-blank).

### `print` options

| Option | Effect |
|---|---|
| `--width N` | Printable width in dots (multiple of 8) |
| `--dither floyd\|threshold\|none` | Halftoning method |
| `--rotate 0\|90\|180\|270` | Clockwise rotation before scaling |
| `--no-trim` | Keep white margins |
| `--dry-run` | Build the job, report its size, send nothing |
| `--preview DIR` | Write the dithered pages as PNG instead of printing |

Plus all the [protocol options](#protocol-options).

## Getting good output

| Content | Recommended settings |
|---|---|
| Text, QR codes, barcodes | `dither = "threshold"`, `blackening = 3` |
| Line art and logos | `dither = "threshold"`, `threshold = 160` |
| Photos | `dither = "floyd"`, `blackening = 4` |
| Faint output | raise `blackening`, then `energy` |
| Smudged or bleeding | lower `blackening`, raise `speed` |
| Streaky, banded output | lower `speed`, or lower `printer.chunk_size` |

Darkness (`blackening`, 1–5) is the coarse control; `energy` (0–65535) is the
fine one. Change darkness first.

## Configuration

The backend reads, in increasing order of precedence:

1. built-in defaults,
2. `%APPDATA%\d100-windows\config.toml` (or `--config PATH`),
3. `D100_*` environment variables,
4. command line options.

`config.example.toml` in the repository root documents every option. Run
`d100 config` to see what is actually in effect.

### Environment variables

`D100_PORT`, `D100_BAUD`, `D100_WIDTH_PX`, `D100_DPI`, `D100_DITHER`,
`D100_ROTATE`, `D100_BLACKENING`, `D100_ENERGY`, `D100_SPEED`,
`D100_LISTEN_HOST`, `D100_LISTEN_PORT`.

### Settings worth knowing about

| Setting | Why you would change it |
|---|---|
| `printer.dialect` | The command language the printer speaks (`escpos` or `tiny`) |
| `printer.port` | Pin the COM port instead of autodetecting |
| `printer.width_px` | Different print head or label width (must be a multiple of 8) |
| `printer.chunk_size` / `chunk_delay_ms` | Slow the stream down if output is corrupted |
| `image.page_height_px` | Force every page to an exact label height |
| `image.trim_margins` | Turn off if you need exact page positioning |
| `image.align` | Where a narrow page sits on a wide roll |
| `image.page_gap_dots` | Blank rows between the pages of one job |
| `escpos.mode` | `raster` (`GS v 0`) or `bitimage` (`ESC *`) |
| `escpos.density` / `heating_time` | Darkness on ESC/POS printers |
| `escpos.feed_lines` | Extra feed after each job; set to 0 for die-cut labels |
| `server.spool_dir` | Keep a copy of every job for debugging |

## Debugging a job

Capture what Windows actually sends:

```toml
[server]
spool_dir = "C:\\Users\\me\\d100-spool"
```

Print something, then inspect the capture:

```powershell
d100 decode "C:\Users\me\d100-spool\job-20260824-120411-123456.prn" --out .\pages
```

This reports the detected format and page geometry and can export each page as
a PNG — which tells you immediately whether a problem is in the Windows
rendering or in this backend.

Replay a capture without going through the spooler:

```powershell
d100 print "C:\Users\me\d100-spool\job-20260824-120411-123456.prn"
```

## Running tests

```powershell
pip install -e ".[dev]"
pytest
```

The protocol tests compare generated packets against captures from the
reference implementation, so they catch any regression in framing, CRC, bit
order or job structure.
