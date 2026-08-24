# Architecture

## The problem

The D100 speaks a proprietary packet protocol over Bluetooth Classic SPP.
Windows applications speak GDI or XPS to the print spooler. Something has to
sit in between.

The obvious answer — "write a printer driver" — is not practical on Windows 11:

* A v3 driver's rendering DLL runs inside `spoolsv.exe` and must be WHQL
  signed. Since 22H2, v3 third-party drivers are deprecated and blocked from
  Windows Update distribution entirely.
* A v4 driver's render filter also has to be signed and packaged.
* Port monitors have to live in `System32` and are heavily restricted since the
  PrintNightmare mitigations.
* Signing anything requires an EV code-signing certificate and Microsoft
  attestation — hundreds of euros per year and a partner account.
* Windows Protected Print Mode (Windows 11 24H2+) removes v3 driver support
  altogether.

## The solution

Do not write a driver. Compose one out of parts Windows already trusts.

```
┌───────────────────────────────────────────────────────────────────────────┐
│ User space, no elevation needed at print time                             │
│                                                                           │
│  Application                                                              │
│      │ GDI / XPS                                                          │
│      ▼                                                                    │
│  Print Spooler  ──►  Microsoft PWG Raster Class Driver   (in-box, signed)  │
│      │                    renders the page to a 1-bit bitmap              │
│      │ PWG Raster stream                                                  │
│      ▼                                                                    │
│  Standard TCP/IP Port Monitor  (in-box, signed)                           │
│      │ RAW / JetDirect to 127.0.0.1:9100                                  │
│      ▼                                                                    │
│  d100 backend  (this repo, plain Python)                                  │
│      │  decode ► scale ► dither ► packetise (ESC/POS or 51 78)            │
│      ▼                                                                    │
│  Virtual COM port  (created by the Windows Bluetooth stack)               │
│      │ Bluetooth Classic SPP, 180-byte bursts, 4 ms apart                 │
│      ▼                                                                    │
│  D100 printer                                                             │
└───────────────────────────────────────────────────────────────────────────┘
```

Every privileged component is a Microsoft one. The only custom code is an
ordinary user-mode program that reads a socket and writes a serial port.

## The data path in detail

### 1. Rendering — done by Windows

The **Microsoft PWG Raster Class Driver** (`prnms007.inf`) is a v4 class driver
that ships with every Windows 10/11 installation. It is normally used for
driverless IPP Everywhere printers. Its output is
[PWG Raster](https://ftp.pwg.org/pub/pwg/candidates/cs-ippraster10-20120420-5102.4.pdf),
which is simply a page header followed by run-length compressed scanlines.

Using it means Windows handles fonts, vector graphics, transparency, ICC
colour, page layout and scaling. The backend never has to interpret a page
description language.

### 2. Transport to the backend — Standard TCP/IP RAW port

The in-box Standard TCP/IP port monitor opens a TCP connection to
`127.0.0.1:9100` per job, streams the rendered data and closes the socket.
Socket close is the end-of-job marker.

SNMP polling is disabled on the port by the install script, because a plain
socket does not answer SNMP and the queue would otherwise be shown as offline.

### 3. Decoding — `d100/pdl.py`

The backend sniffs the first bytes of the stream and picks a decoder:

| Magic | Format | Decoder | Extra software |
|---|---|---|---|
| `RaS2` / `2SaR` | PWG Raster | built in | none |
| `%PDF-` | PDF | `pypdfium2` | pip package |
| `%!PS` | PostScript | Ghostscript | external |
| `\x1b%-12345X` | PJL wrapper | unwrapped, then re-sniffed | — |
| `\x89PNG`, `BM`, JFIF, TIFF | image | Pillow | none |
| anything else | plain text | Pillow | none |

Each decoder yields one grayscale `PIL.Image` per page.

### 4. Rasterizing — `d100/raster.py`

Per page:

1. convert to 8-bit grayscale,
2. optional inversion and rotation,
3. **trim white margins** — an A4 layout on a 110 mm roll otherwise wastes most
   of the label,
4. scale to exactly `printer.width_px` dots preserving aspect ratio,
5. dither to 1 bit (Floyd–Steinberg by default, hard threshold for text and
   barcodes),
6. produce a byte-per-pixel buffer where `1` means "burn this dot".

### 5. Packetising — `d100/escpos.py` or `d100/protocol.py`

The backend supports two command languages, selected with `printer.dialect`:

* **ESC/POS** (default) — rows are packed MSB first and emitted as `GS v 0`
  raster bands, or `ESC *` column bands on older firmware.
* **Tiny `51 78` packets** — each row becomes one packet, run-length encoded
  where that helps.

`d100 identify` determines which one a given printer accepts. Full details in
[PROTOCOL.md](PROTOCOL.md).

### 6. Sending — `d100/transport.py`

Bytes go out over the virtual COM port in 180-byte bursts with a 4 ms gap,
after a 300 ms settle delay following the port opening (RFCOMM drops the first
bytes otherwise). These printers have a tiny receive buffer; on the `51 78`
dialect the printer signals `51 78 AE 01 01 00 10 70 FF` when it fills and the
backend stops until `51 78 AE 01 01 00 00 00 FF` arrives.

## Choosing a driver

| Driver | Spool format | Extra software | Page sizes | Usable? |
|---|---|---|---|---|
| **Microsoft PWG Raster Class Driver** | PWG Raster | none | Letter and A4 only | **Yes — use this.** Bitmap in, bitmap out. |
| Microsoft Print To PDF | PDF | `pypdfium2` | 34, incl. `NorthAmerica4x6` | **No.** Always opens a *Save PDF* dialog, whatever port it is bound to. |
| Microsoft PS Class Driver | PostScript | Ghostscript | driver dependent | Fallback; larger spool files. |
| Microsoft PCL6 Class Driver | PCL XL | Ghostscript (GhostPCL) | driver dependent | Least tested. |

No in-box class driver both streams to a port *and* offers label-sized pages,
and none of them honour custom server forms. Label geometry is therefore
handled in the backend with `image.fit = "contain"` and `image.page_height_px`
rather than by the Windows page size. `scripts\Set-D100PageSize.ps1` lists what
a queue supports.

Switch at any time:

```powershell
.\scripts\Install-D100Printer.ps1 -DriverName 'Microsoft PS Class Driver'
```

## Design decisions

**Why a TCP port and not a file port?**
A file port would need a fixed output path, which serialises badly and makes
end-of-job detection racy. A socket gives a clean job boundary and natural
concurrency.

**Why loopback only?**
The backend accepts arbitrary bytes and hands them to decoders including
Ghostscript. Binding to `127.0.0.1` keeps that surface off the network. Do not
change `server.host` unless you understand the consequences.

**Why a scheduled task and not a Windows service?**
The outgoing Bluetooth COM port belongs to the interactive user's pairing. A
`LocalSystem` service often cannot open it. A logon-triggered task runs in the
right context.

**Why pace the writes?**
The printer acknowledges nothing at the SPP level and silently drops data when
its buffer overflows, producing lines of noise. The 180 byte / 4 ms pattern
matches the reference implementation's profile for this model.

**Why stream pages as one job?**
Continuous-roll printers have no concept of a page. Sending the reposition
sequence between pages would eject blank paper; instead pages are concatenated
and `image.page_gap_dots` inserts a configurable blank strip.

## Source map

| File | Responsibility |
|---|---|
| `src/d100/escpos.py` | ESC/POS raster and bit image output |
| `src/d100/protocol.py` | `51 78` packet framing, CRC-8, line encoding |
| `src/d100/identify.py` | Labelled test jobs for every candidate command language |
| `src/d100/raster.py` | Grayscale page → 1-bit dot raster |
| `src/d100/pdl.py` | PWG / PDF / PostScript / image / text decoding |
| `src/d100/transport.py` | COM port discovery, paced writes, flow control |
| `src/d100/job.py` | Page pipeline and dialect selection |
| `src/d100/server.py` | RAW port 9100 listener |
| `src/d100/config.py` | TOML + environment configuration |
| `src/d100/cli.py` | `d100` command line |
| `scripts/*.ps1` | Queue, port, paper size and autostart management |
