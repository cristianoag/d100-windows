# Installing on Windows 11

This guide takes about 15 minutes. Every command is shown in full; nothing has
to be compiled and no driver signing is involved.

At the end you will have a printer called **D100 Thermal** in the Windows print
dialog of every application.

---

## Step 0 — What you need

* Windows 11 (Windows 10 22H2 also works)
* A D100 thermal printer with paper loaded and a charged battery
* Bluetooth on the PC
* Administrator rights (only for steps 3 and 6)

---

## Step 1 — Pair the printer over Bluetooth

The D100 uses **Bluetooth Classic** (not Bluetooth LE). When it pairs, Windows
normally creates an *outgoing* virtual COM port for it automatically — there is
nothing else to configure.

1. Switch the D100 on and make sure it is in pairing mode (most units start
   advertising automatically; some need the feed button held for ~3 seconds).
2. Open **Settings → Bluetooth & devices → Add device → Bluetooth**.
3. Pick the entry that starts with **D100**. If a PIN is requested try `0000`
   or `1234`.
4. Wait for *"Your device is ready to go"*.

You will confirm the COM port in step 2 with `d100 ports`. Come back here only
if no outgoing port shows up.

> **Windows 11 has no "Services" tab.** Older guides tell you to open *Devices
> and Printers*, right-click the device and tick *Serial port (SPP)*. Windows 11
> moved paired Bluetooth devices to Settings, where the only action is
> **Remove device**. Use the COM Ports dialog below instead.

### If no outgoing port appeared

Add one by hand:

1. **Settings → Bluetooth & devices → Devices**, scroll to the bottom and click
   **More Bluetooth settings** (or press <kbd>Win</kbd>+<kbd>R</kbd> and run
   `control bthprops.cpl`, then **More Bluetooth options**).
2. Go to the **COM Ports** tab.
3. Click **Add… → Outgoing**, choose the **D100** device, pick its serial
   service and confirm.

### Confirming which COM port is the printer

Windows creates a local **incoming** port as well, which cannot reach the
printer. The two are easy to tell apart from the device instance ID: the
outgoing one ends with the printer's Bluetooth address, the incoming one with
twelve zeros.

```powershell
Get-PnpDevice -Class Ports -PresentOnly |
    Where-Object InstanceId -match 'BTHENUM' |
    Select-Object FriendlyName, InstanceId | Format-List
```

```
FriendlyName : Standard Serial over Bluetooth link (COM5)
InstanceId   : BTHENUM\{00001101-...}_LOCALMFG&0000\7&1370A6BF&0&000000000000_00000000
                                                              ^^^^^^^^^^^^ incoming

FriendlyName : Standard Serial over Bluetooth link (COM6)
InstanceId   : BTHENUM\{00001101-...}_VID&000205AC_PID&0239\7&1370A6BF&0&0231B16D7116_C00000000
                                                                        ^^^^^^^^^^^^ the D100's address
```

`d100 ports` does this for you, so you normally do not need the command above.

> **The RFCOMM link is created on demand.** The printer will show as
> "Connected" only while something has the COM port open. It looking
> "disconnected" in Settings is normal and not a problem.

---

## Step 2 — Install the backend

Open **PowerShell** (normal, not elevated) in the folder where you cloned this
repository:

```powershell
cd "path\to\d100-windows"

# Create an isolated Python environment
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies and the d100 command
pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

Check the install and find the printer's COM port:

```powershell
d100 ports
```

```
PORT     KIND                 BT DEVICE                DESCRIPTION
COM5     bluetooth incoming   -                        Standard Serial over Bluetooth link (COM5)
COM6     bluetooth outgoing   D100_7116                Standard Serial over Bluetooth link (COM6)

Only an 'outgoing' port can reach the printer.
Configured port 'auto' resolves to: COM6
```

`auto` prefers an **outgoing** port belonging to a device named like a D100, so
it usually picks the right one without any configuration. If several outgoing
ports are listed, note them — you will confirm which one works in step 5.

---

## Step 3 — Create the Windows print queue

Open **PowerShell as Administrator**, go to the repository folder and run:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\Install-D100Printer.ps1
```

The script:

1. installs the in-box **Microsoft PWG Raster Class Driver**,
2. creates a Standard TCP/IP RAW port `D100_LOCAL` → `127.0.0.1:9100`,
3. turns off SNMP polling on that port (otherwise the queue reports *offline*),
4. creates the print queue **D100 Thermal**,
5. restarts the Print Spooler.

Useful options:

```powershell
# Also make it the default printer
.\scripts\Install-D100Printer.ps1 -SetDefault

# Different name, or a different in-box driver
.\scripts\Install-D100Printer.ps1 -PrinterName 'Label Printer' `
                                  -DriverName 'Microsoft PS Class Driver'
```

> **Which driver?** Stick with **PWG Raster**. It hands the backend a plain
> bitmap, so no extra software is needed. *PS* and *PCL6* require Ghostscript;
> *Print To PDF* requires `pypdfium2` (already in `requirements.txt`) but is
> slower. See [ARCHITECTURE.md](ARCHITECTURE.md#choosing-a-driver).

---

## Step 4 — Configure the backend

Copy the example configuration and edit it:

```powershell
$dir = "$env:APPDATA\d100-windows"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Copy-Item .\config.example.toml "$dir\config.toml"
notepad "$dir\config.toml"
```

The only value most people need to change is the COM port:

```toml
[printer]
port = "COM6"     # instead of "auto"
```

Verify what the backend will actually use:

```powershell
d100 config
```

### Confirm the command language

Printers sold as "D100" come from several manufacturers and do not all speak
the same language. The default is ESC/POS, which is what most of them use. To
be sure:

```powershell
d100 identify
```

This sends a small labelled test job in each candidate language and most of
them print their own name, so the paper tells you the answer:

| Printed | Set in `config.toml` |
|---|---|
| step 3, a solid bar | `dialect = "escpos"`, `[escpos] mode = "raster"` (default) |
| step 4, a solid bar | `dialect = "escpos"`, `[escpos] mode = "bitimage"` |
| step 9 or 10, a solid bar | `dialect = "tiny"` |
| `5 TSPL`, `6 ZPL`, `7 CPCL`, `8 EPL` | not implemented — see [PROTOCOL.md](PROTOCOL.md#identifying-an-unknown-printer) |

### Confirm the print width

```powershell
d100 probe
```

Solid blocks are printed at 96, 192, 384, 576, 832 and 864 dots. Measure the
widest one that came out full width and set `printer.width_px` to match.

---

## Step 5 — Start the backend and test

In the activated environment:

```powershell
d100 serve
```

```
12:04:11 INFO    d100.transport: auto-selected COM6 (D100_7116)
12:04:11 INFO    d100.server: listening for print jobs on 127.0.0.1:9100
12:04:11 INFO    d100.server: printer port: COM6 @ 115200 baud
```
Leave that window open. In a **second** PowerShell window (activate the venv
again) print the built-in test pattern:

```powershell
cd "path\to\d100-windows"
.\.venv\Scripts\Activate.ps1
d100 selftest
```

A framed box with a grey ramp should come out of the printer.

*Nothing printed?* Try the other Bluetooth COM port:

```powershell
d100 --port COM5 selftest
```

Then put the working port in `config.toml`.

### Now print from an application

1. Open Notepad, type something, **Ctrl+P**.
2. Choose **D100 Thermal** and print.
3. The `d100 serve` window logs the job and the label comes out.

---

## Step 6 — Optional: a label-sized page

By default Windows lays every document out for A4 or Letter and the backend
then scales the page down to the print width, which shrinks everything to about
half size. For labels, give Windows a page size that matches the roll.

**The in-box PWG Raster class driver only offers Letter and A4.** It cannot do
label sizes and it ignores custom server forms. Check what your queue offers:

```powershell
.\scripts\Set-D100PageSize.ps1
```

If only two sizes are listed, rebind the queue to **Microsoft Print To PDF**,
which has 34 page sizes built in including `NorthAmerica4x6`
(101.6 × 152.4 mm — the same 1:1.5 aspect as a 100 × 150 mm label):

```powershell
# elevated
.\scripts\Install-D100Printer.ps1 -DriverName 'Microsoft Print To PDF'

# normal PowerShell
.\scripts\Set-D100PageSize.ps1 -PageSize NorthAmerica4x6
```

The backend detects PDF automatically, so nothing else changes.

Then work out the matching backend settings:

```powershell
d100 media 100x150
```

> **Custom sizes.** `Add-D100PaperSize.ps1` registers a server form, which some
> third-party drivers pick up. None of the in-box class drivers do, so use one
> of their built-in sizes instead.

Then in **Settings → Printers & scanners → D100 Thermal → Printing
preferences**, select the new size. Adjust `-HeightMm` to your labels; create
as many sizes as you need.

---

## Step 7 — Optional: start the backend automatically

The queue only accepts jobs while the backend is running. Register it as a
scheduled task that starts at sign-in:

```powershell
.\scripts\Install-D100Service.ps1
```

It runs `pythonw -m d100 serve` hidden and appends output to
`%LOCALAPPDATA%\d100-windows\backend.log`.

Manage it with:

```powershell
Get-ScheduledTask -TaskName 'D100 Print Backend'
Stop-ScheduledTask  -TaskName 'D100 Print Backend'
Start-ScheduledTask -TaskName 'D100 Print Backend'
Get-Content "$env:LOCALAPPDATA\d100-windows\backend.log" -Tail 40 -Wait
```

---

## Uninstalling

```powershell
# Normal PowerShell
.\scripts\Uninstall-D100Service.ps1

# Elevated PowerShell
.\scripts\Uninstall-D100Printer.ps1

# Optional cleanup
Remove-Item "$env:APPDATA\d100-windows" -Recurse
Remove-Item .\.venv -Recurse
```

Then remove the Bluetooth pairing in **Settings → Bluetooth & devices**.

---

## Checklist

| Check | Command | Expected |
|---|---|---|
| Printer paired | `d100 ports` | a `bluetooth outgoing` port is listed |
| Command language | `d100 identify` | one of the steps prints |
| Backend reachable | `Test-NetConnection 127.0.0.1 -Port 9100` | `TcpTestSucceeded : True` |
| Queue exists | `Get-Printer -Name 'D100 Thermal'` | `PortName : D100_LOCAL` |
| Port is RAW | `Get-PrinterPort -Name 'D100_LOCAL'` | `PrinterHostAddress : 127.0.0.1` |
| End to end | `d100 selftest` | test pattern printed |

If any of these fail, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
