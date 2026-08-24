# d100-windows

Use a **D100 Bluetooth thermal printer as a normal Windows printer.**

After installation the printer shows up in the Windows print dialog of every
application — Word, Edge, Notepad, Excel, anything — and printing to it produces
output on the D100 over Bluetooth.

```
┌──────────────┐   GDI/XPS   ┌───────────────────────┐  PWG Raster  ┌──────────────┐    ESC/POS      ┌────────┐
│ Any Windows  │ ──────────► │  "D100 Thermal" queue │ ───────────► │ d100 backend │ ──────────────► │  D100  │
│ application  │             │  in-box class driver  │ TCP 9100     │ (this repo)  │  Bluetooth SPP  │ printer│
└──────────────┘             └───────────────────────┘  loopback    └──────────────┘   (virtual COM) └────────┘
```

## What this actually is

Windows 11 will not load an unsigned kernel printer driver, and getting a real
driver signed requires an EV certificate plus Microsoft attestation. So this
project does **not** ship a kernel driver. Instead it uses the supported,
signed, in-box building blocks that Windows already provides:

| Piece | What it is |
|---|---|
| Print queue | A normal Windows printer, so every app can use it |
| Driver | **Microsoft PWG Raster Class Driver** — ships with Windows, already signed |
| Port | Standard TCP/IP RAW port on `127.0.0.1:9100` |
| Backend | A small Python service in this repo that converts the raster and talks Bluetooth |

Windows does all the document rendering. The backend only has to turn a
finished bitmap into the printer's own command packets. Nothing is installed
into the kernel, nothing needs signing, and everything can be removed with one
script.

## Quick start

```powershell
# 1. Pair the D100 in Windows Settings > Bluetooth & devices
# 2. Install the Python backend
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .

# 3. Create the Windows print queue (elevated PowerShell)
.\scripts\Install-D100Printer.ps1

# 4. Start the backend
d100 ports          # confirm which COM port the printer got
d100 identify       # confirm which command language it speaks
d100 serve          # leave this running (or use Install-D100Service.ps1)

# 5. Print
d100 selftest
```

The full walkthrough is in [docs/INSTALL.md](docs/INSTALL.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | Step-by-step Windows 11 installation guide |
| [docs/USAGE.md](docs/USAGE.md) | Printing, tuning quality, CLI reference, configuration |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the pieces fit together and why |
| [docs/PROTOCOL.md](docs/PROTOCOL.md) | The D100 wire protocol, command by command |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Symptoms, causes and fixes |

## Requirements

* Windows 11 (also works on Windows 10 22H2)
* Python 3.11 or newer
* A D100 paired over Bluetooth with the *Serial port (SPP)* service enabled

Optional: Ghostscript, only if you choose the PostScript or PCL6 class driver
instead of the recommended PWG Raster one.

## Printer defaults

| Property | Value |
|---|---|
| Command language | **ESC/POS** (`GS v 0` raster). `51 78` packets also supported |
| Print width | 864 dots (108 mm at 203 dpi) |
| Resolution | 203 dpi |
| Colour | 1-bit black and white |
| Transport | Bluetooth Classic SPP, 115200 baud, 180-byte bursts |

All of these are configurable — see [config.example.toml](config.example.toml).

> **Not sure what your printer speaks?** Run `d100 identify`. It sends a small
> labelled test job in each candidate language (ESC/POS, TSPL, ZPL, CPCL, EPL,
> `51 78` packets) and the one that prints tells you the answer.

## Credits

The `51 78` packet dialect was derived from
[Dejniel/TiMini-Print](https://github.com/Dejniel/TiMini-Print), a
cross-platform Python tool for these printers. That packet builder is
byte-for-byte verified against it (see `tests/test_protocol.py`).

## Licence

MIT — see [LICENSE](LICENSE).
