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

```powershell
d100 media 100x150
```

This converts the size to dots at your configured resolution and prints the
settings to use. For 100 × 150 mm at 203 dpi:

```toml
[printer]
width_px = 800          # 100 mm at 203 dpi, rounded to a multiple of 8
dpi = 203

[image]
page_height_px = 1199   # 150 mm
fit = "contain"         # scale the page into the label, never crop
trim_margins = true     # ignore the page size Windows used
align = "center"
valign = "top"

[escpos]
feed_lines = 0          # no extra feed, so labels stay in register
```

Two settings do the work:

* **`page_height_px`** fixes the label pitch. Every page is padded with white or
  cropped to exactly this height, so the pitch never drifts however long the
  document happens to be.
* **`fit = "contain"`** scales the whole page into `width_px × page_height_px`
  without distorting or cropping it. Combined with `trim_margins = true`, the
  Windows page size stops mattering: the backend crops the white border away
  and fits whatever is left onto the label.

### Why the Windows page size is usually A4 anyway

None of the in-box class drivers can do label-sized pages:

| Driver | Page sizes | Sends to a port? |
|---|---|---|
| Microsoft PWG Raster Class Driver | **Letter and A4 only** | yes |
| Microsoft Print To PDF | 34, incl. `NorthAmerica4x6` | **no** — always opens a *Save PDF* dialog |

Custom server forms created with `Add-D100PaperSize.ps1` are ignored by both.
So stay on the PWG Raster driver and let `fit = "contain"` handle the geometry.

List what a queue supports at any time:

```powershell
.\scripts\Set-D100PageSize.ps1
```

If your document is A4-shaped (1:1.414) and the label is 1:1.5, `contain`
leaves a thin white strip at the bottom. To avoid it, lay the document out at
the label's aspect ratio — in Acrobat, a 100 × 150 mm PDF page printed
*Fit to page* onto A4 gives exactly the right proportions once the margins are
trimmed.

### Calibrating against a real label

`d100 media` gives you the arithmetic; the printer rarely agrees with it
exactly. Print a ruled frame and measure it:

```powershell
d100 calibrate
```

The page is exactly `printer.width_px` × `image.page_height_px`, with a solid
bar on its first rows, a border, and ticks every 10 mm.

| What you see | What to change |
|---|---|
| Frame wider or narrower than the label | `printer.width_px` |
| 10 mm ticks do not measure 10 mm | `printer.dpi`, then re-run `d100 media` |
| Frame runs onto the next label | lower `image.page_height_px` |
| Solid bar starts below the label's top edge | negative `image.top_offset_dots` |

At 203 dpi there are **8 dots per millimetre**, so 1 mm of correction is 8
dots.

Once a single frame looks right, check that the pitch holds across a run:

```powershell
d100 calibrate --repeat 5
```

Five numbered frames are printed as five separate jobs. Each should land on its
own label in the same position. If they creep down the roll, the top-of-form
command is wrong — see below.

### Making the page fill the label

`image.fit` decides how a page that is not the label's shape is scaled:

| Mode | Fills the label | Loses content | Distorts |
|---|---|---|---|
| `width` | n/a | no | no |
| `contain` | no, leaves a white margin | **no** | no |
| `cover` | yes | **yes, crops the overflow** | no |
| `fill` | yes | no | yes, by the aspect difference |

A4 is 1:1.414 and a 100 × 150 label is 1:1.5, but what actually matters is the
shape of the content *after* `trim_margins` has cropped the white border. If
that is taller than the label, `cover` trims the excess off the **bottom** (or
whichever edge `valign` points away from) — which silently loses the end of the
document.

For a typical A4 page onto a 100 × 150 label:

```
contain  94% of the label covered, nothing lost
cover   100% covered, ~9 mm cut off the bottom
fill    100% covered, nothing lost, ~6% vertical stretch
```

So use `contain` when nothing may be lost, and `fill` when the label must be
filled and a few percent of stretch is acceptable. `cover` is only right when
the page has margins you are happy to discard.

The backend logs a warning whenever `cover` discards anything:

```
fit=cover discarded 0 dots horizontally and 73 vertically (center/top edge)
```

Check before wasting labels:

```powershell
d100 print label.pdf --fit contain --preview .\out
d100 print label.pdf --fit fill    --preview .\out
```

### Blank labels between every page of a job

`ESC @` (reset) makes some label firmware re-calibrate, which ejects a label.
The backend therefore sends it **once per job**, never once per page. If blank
labels still appear, stop sending it at all:

```toml
[escpos]
init = false
```

The reset is only there to clear any leftover state from a previous job, so
dropping it is safe as long as nothing else talks to the printer.

### Guaranteeing one page per label

Give the page a margin rather than trying to fill the label exactly. The margin
absorbs the printer's late start and the gap sensor's tolerance, so a page can
never spill onto the next label:

```powershell
d100 media 100x150 --margin-mm 10
```

```
height 150 mm -> 1199 dots  (150.0 mm)
       less a 10 mm safety margin -> 1119 dots (140.0 mm)
```

```toml
[image]
page_height_px = 1119
fit = "contain"
```

With `fit = "contain"` the content is scaled down to fit the shorter page, so
nothing is lost - it just prints slightly smaller. Reduce `--margin-mm` once a
run of five prints is reliably one label each.

### Multi-page documents

When `escpos.form_feed` is set, every page is sent as its own positioned job, so
a two-page document prints on two labels, each aligned to its own gap. Watch the
log to see how many pages Windows actually produced:

```
received 525279 bytes (pwg)
page 1: 800 x 1190 dots
page 2: 800 x 1190 dots
printed 2 page(s), 2380 dot rows
```

If a print consumes more labels than you expected, check that number first — an
A4 document that looks like one page in the application can easily be two.

With `form_feed = "none"` (continuous roll) the pages are concatenated into a
single job instead, separated by `image.page_gap_dots`.

### A blank label comes out between prints

The top-of-form command runs after printing by default, which advances a whole
label before the next job starts. Run it *before* printing instead, so the
paper stops where the print ended:

```toml
[escpos]
form_feed_at = "start"
```

### Labels wasted at the start of a run

With `form_feed_at = "start"`, the first job searches for the next gap from
wherever the paper happens to be, which ejects a label or two. Once a run is
under way the position is known and no more are lost, so this is a one-off
cost per `d100 serve` session.

To avoid it, load the roll with a label edge at the print head (or press the
feed button once) and let the first job trust that position:

```toml
[escpos]
form_feed_skip_first = true
```

If the paper is *not* aligned when the first job arrives, that print will land
in the wrong place - only the first one.

### One print uses two labels

Two different causes, and they need different fixes.

**The print starts partway down a label.** Nothing advanced the paper to the
next label's leading edge, so each job begins where the last one stopped and
drifts across the die cut. The printer needs a top-of-form command; which one
it honours is firmware specific:

```powershell
d100 probe --formfeed
```

Four bars are printed, each ending with a different command. Whichever one
leaves the next bar at the top of a fresh label is the answer:

```toml
[escpos]
form_feed = "ff"      # none | ff | gs_ff | esc_ff
```

**The print starts at the top but runs past the bottom.** The page is taller
than the printable area. `image.page_height_px` has to be a little **shorter**
than the label — 150 mm is 1199 dots at 203 dpi, but around 1180 usually fits.
Lower it until one print consumes one label.

Keep `escpos.feed_lines = 0` in both cases; a trailing line feed adds to the
overrun and fights the top-of-form command.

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
| `d100 calibrate` | Print a ruled frame the size of the configured label |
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
d100 probe --formfeed                      # which command finds the next label?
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
