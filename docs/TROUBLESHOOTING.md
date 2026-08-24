# Troubleshooting

Work down the chain: printer → Bluetooth → backend → port → queue → application.

```powershell
d100 ports                                   # 1. Bluetooth COM port exists
d100 selftest                                # 2. backend can drive the printer
Test-NetConnection 127.0.0.1 -Port 9100      # 3. backend is listening
Get-Printer -Name 'D100 Thermal'             # 4. queue is bound to the port
Get-PrintJob -PrinterName 'D100 Thermal'     # 5. jobs are moving
```

---

## Bluetooth and the COM port

### The device Properties dialog has no "Services" tab

It does not exist in Windows 11. Paired Bluetooth devices moved to
**Settings → Bluetooth & devices**, where the only action offered is *Remove
device*. You do not need that tab: Windows creates the outgoing SPP port
automatically when a Bluetooth Classic device that advertises the Serial Port
Profile is paired.

Run `d100 ports` first — the port is usually already there.

### `d100 ports` shows only an "incoming" port

The outgoing port is missing. Add it by hand:

1. **Settings → Bluetooth & devices → Devices → More Bluetooth settings**
   (or <kbd>Win</kbd>+<kbd>R</kbd> → `control bthprops.cpl` → **More Bluetooth
   options**).
2. **COM Ports** tab → **Add… → Outgoing**.
3. Choose the **D100**, pick its serial service, confirm.

If the D100 is not offered in that dialog, it paired as **Bluetooth LE** rather
than Classic. Check with:

```powershell
Get-PnpDevice -PresentOnly |
    Where-Object FriendlyName -like 'D100*' |
    Select-Object FriendlyName, InstanceId
```

* `BTHENUM\DEV_...` → Bluetooth Classic, SPP is available.
* `BTHLE\DEV_...` or `BTHLEDEVICE\...` → Bluetooth LE. Remove the pairing,
  switch the printer fully off and on, and pair again from
  **Add device → Bluetooth**; the LE advertisement is sometimes picked up first.

### Which COM port belongs to the printer?

Match the Bluetooth address in the device instance ID:

```powershell
Get-PnpDevice -Class Ports -PresentOnly |
    Where-Object InstanceId -match 'BTHENUM' |
    Select-Object FriendlyName, InstanceId | Format-List
```

The outgoing port ends with the printer's 12-hex-digit address
(`...&0&0231B16D7116_C00000000`); the local incoming port ends with
`...&0&000000000000_00000000`. `d100 ports` shows this as `bluetooth outgoing`
versus `bluetooth incoming`, together with the paired device name.

### Settings shows the printer as "Not connected"

That is normal. Windows only establishes the RFCOMM link when something opens
the COM port, so the device stays "disconnected" until a print job runs.

### "Could not open COM6: could not open port ... Access is denied"

Something else holds the port:

* another `d100 serve` instance,
* a serial terminal (PuTTY, Arduino IDE, ...),
* the vendor Android/Windows app running through a bridge.

Close it, then retry.

### "Could not open COM6: ... The semaphore timeout period has expired"

The printer is off, asleep or out of range. Switch it on, then retry. Windows
only actually establishes the RFCOMM link when the port is opened, so this is
the normal error for an unreachable printer.

### Opening the port succeeds but nothing prints

You may be using the incoming port. Try the other one:

```powershell
d100 --port COM5 selftest
d100 --port COM6 selftest
```

Put the working one in `config.toml`.

### The port number changes after sleep or reboot

Leave `port = "auto"` in `config.toml`; auto-selection matches on the paired
device name rather than the port number.

---

## Nothing prints

### Printing asks me to save a PDF file

The queue is bound to the **Microsoft Print To PDF** driver. That driver always
opens its *Save PDF* dialog, whatever port it is bound to, so it can never feed
the backend. Switch back:

```powershell
# elevated
.\scripts\Install-D100Printer.ps1 -DriverName 'Microsoft PWG Raster Class Driver'
```

It only offers Letter and A4 page sizes, which is fine — set the label geometry
in the backend instead with `d100 media 100x150`. See
[USAGE.md](USAGE.md#fixed-size-labels).

### Windows says the document printed, but nothing came out

The RAW port protocol has no way to report status back, so the spooler marks a
job complete as soon as the bytes are accepted. Anything that goes wrong after
that - printer switched off, unsupported spool format, Bluetooth dropout - is
only visible in the backend log:

```powershell
Get-Content "$env:LOCALAPPDATA\d100-windows\d100.log" -Tail 40 -Wait
```

`d100 serve` always mirrors its output there, whether it is run interactively or
as the scheduled task.

### Windows says the document cannot be printed

Check, in this order:

```powershell
Get-Printer -Name 'D100 Thermal' | Format-List DriverName, PortName, PrinterStatus
.\scripts\Set-D100PageSize.ps1                      # is the page size supported?
Test-NetConnection 127.0.0.1 -Port 9100             # is the backend listening?
Get-WinEvent -LogName Microsoft-Windows-PrintService/Admin -MaxEvents 10
```

Common causes:

* **`DriverName` is `Microsoft Print To PDF`** - it opens a save dialog instead
  of printing; see the entry above.
* **The page size is not one the driver supports.** This happens after switching
  drivers, because the print ticket keeps the old size. Reset it:
  `.\scripts\Set-D100PageSize.ps1 -PageSize NorthAmericaLetter`
* **The backend is not listening**, so the port cannot be opened.

Test the Windows half on its own, without the application:

```powershell
"hello" | Out-Printer -Name 'D100 Thermal'
Get-PrintJob -PrinterName 'D100 Thermal'
```

If the queue empties with no error, Windows is fine and the problem is in the
application or the backend - check the log file.

### Jobs pile up in the queue

The backend is not running or not reachable.

```powershell
Test-NetConnection 127.0.0.1 -Port 9100
```

`TcpTestSucceeded : False` → start it:

```powershell
d100 serve
# or
Start-ScheduledTask -TaskName 'D100 Print Backend'
```

If you use the scheduled task, check its log:

```powershell
Get-Content "$env:LOCALAPPDATA\d100-windows\backend.log" -Tail 40
```

### The queue says "Offline" or "Error"

SNMP polling on the port is on. The install script disables it; if the port was
created by hand, fix it:

```powershell
$key = 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\Standard TCP/IP Port\Ports\D100_LOCAL'
Set-ItemProperty -Path $key -Name 'SNMP Enabled' -Value 0 -Type DWord
Set-ItemProperty -Path $key -Name 'Protocol'     -Value 1 -Type DWord
Restart-Service Spooler -Force
```

Then right-click the printer → **See what's printing** → **Printer** → untick
**Use Printer Offline**.

### The backend logs "cannot render job: unsupported ..."

The driver produced a format the backend cannot decode. Check what arrived:

```toml
[server]
spool_dir = "C:\\Users\\me\\d100-spool"
```

```powershell
d100 decode "C:\Users\me\d100-spool\job-....prn"
```

* Detected as `ps` or `pcl` → install Ghostscript
  (`winget install --id ArtifexSoftware.GhostScript`) or switch the queue back
  to the PWG Raster driver.
* Detected as `pdf` → `pip install pypdfium2`.
* Detected as `unknown` → switch driver:
  `.\scripts\Install-D100Printer.ps1 -DriverName 'Microsoft PWG Raster Class Driver'`.

### `Add-PrinterDriver` fails during installation

The class driver is not present in this Windows edition. List what is
available:

```powershell
Select-String -Path C:\Windows\INF\prnms*.inf -Pattern 'Class Driver'
```

Then install the printer with one that is listed, for example:

```powershell
.\scripts\Install-D100Printer.ps1 -DriverName 'Microsoft Print To PDF'
```

---

## Output quality

### Nothing prints, but the vendor app can print

The hardware is fine, so the command language is wrong. Printers sold as "D100"
come from several manufacturers and speak completely different languages: this
project implements the `51 78` packet dialect, but yours may be TSPL, ESC/POS,
CPCL, ZPL or EPL.

Find out which:

```powershell
d100 identify
```

Each step sends a small labelled test job and most of them print their own
name, so the paper tells you the answer directly. See
[USAGE.md](USAGE.md#identify) for the full list.

Once you know, the fix depends on the answer:

* a `tiny-*` step worked → set `protocol.encoding` and `protocol.packet_prefix`
  to match, and continue with the sweeps below;
* any other step worked → the backend needs an emitter for that language, which
  is a code change rather than a setting.

### The paper does not move at all with `rle`, but does with `raw`

Your unit does not implement the `0xBF` run-length line command; it silently
discards those packets. Switch to uncompressed lines:

```toml
[protocol]
encoding = "raw"
```

Jobs get bigger (108 bytes per line instead of a handful) and therefore slower,
but everything else works normally.

**Important:** re-run any other diagnostic with `--encoding raw` as well, or the
sweeps below will produce nothing regardless of the setting being tested.

### The paper feeds but comes out blank

This is the most common first-run problem. Work through it in this order.

**1. Is the thermal paper the right way round?**
Thermal paper only darkens on its coated side, and the coating must face the
print head. Scratch the paper hard with a fingernail or a coin: the coated side
leaves a dark mark. If your mark is on the side facing *away* from the head,
flip the roll.

**2. Does a solid black block print?**

```powershell
d100 selftest --solid --encoding raw --blackening 5
```

A solid block is the easiest thing for a thermal head to produce. If that
prints, the link and the protocol are fine and the problem is contrast or
dithering — jump to [Faint or uneven](#faint-or-uneven).

**3. Check the bit polarity.**

```powershell
d100 probe --polarity --encoding raw
```

Two blocks are printed: the first sends `1` bits for black, the second sends
`0` bits. If the *second* one burns, your head has the opposite polarity:

```toml
[protocol]
invert_bits = true
```

This matters because a solid black page of all-`1` bits produces a completely
blank label on an inverted head — exactly the symptom above.

**4. Sweep the burn energy.**

```powershell
d100 probe --energy-sweep --encoding raw
```

Five blocks are printed at 2000, 5000, 8000, 12000 and 20000. Note the first
one that appears and put it in `config.toml`:

```toml
[protocol]
energy = 12000
blackening = 5
```

Some rolls (especially synthetic or laminated label stock) need far more energy
than the 5000 default.

**5. Sweep the print width.**

```powershell
d100 probe --encoding raw
```

This prints solid blocks at 96, 192, 384, 576, 832 and 864 dots. Printers
reject line packets whose payload does not match their head width, which
produces exactly this symptom: the paper advances, nothing is burned.

* Measure the widest block that printed. Its width in dots is your
  `printer.width_px`.
* If only the narrow blocks printed, your unit has a smaller head than the
  864 dots assumed here.

```toml
[printer]
width_px = 384      # whatever worked
```

**6. Try the other bit order and print mode.**

```powershell
d100 selftest --solid --encoding raw --msb-first
d100 selftest --solid --encoding raw --text-mode
```

A solid black block is symmetric, so if a block prints either way but real
images come out as noise, the bit order is wrong — set `lsb_first = false`.

**7. Increase the settle delay after connecting.**
If the very first bytes of a job are lost, the darkness and energy commands
never arrive and the printer burns nothing while still feeding paper.

```toml
[printer]
connect_delay_ms = 800
```

### Faint or uneven

Raise darkness first, then energy:

```toml
[protocol]
blackening = 5
energy = 8000
```

### Garbled lines, random noise, output stops mid-page

The stream is outrunning the printer's buffer. Slow it down:

```toml
[printer]
chunk_size = 120
chunk_delay_ms = 8
```

Also make sure `flow_control = true`.

### Text is tiny

Windows laid the document out for A4 and the backend scaled it to 864 dots.
Register a label-sized paper size and select it:

```powershell
.\scripts\Add-D100PaperSize.ps1 -WidthMm 109.7 -HeightMm 150
```

### Image is mirrored or upside down

```toml
[image]
rotate = 180
```

### Photos look muddy, text looks ragged

Choose the right halftoning:

```toml
[image]
dither = "floyd"        # photos
# dither = "threshold"  # text, barcodes, line art
```

### Too much blank paper before or after the label

```toml
[protocol]
feed_padding = 0
post_print_feed_count = 0
```

`image.trim_margins = true` (the default) removes white borders from the
document itself.

### Content is cut off at the right edge

`printer.width_px` is larger than the head. Confirm the printable width and set
it to a multiple of 8.

---

## Installation and scripts

### "running scripts is disabled on this system"

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

### `Add-D100PaperSize.ps1` cannot open the print server

The script reports the Win32 error for each name it tried. Common causes:

| Error | Meaning | Fix |
|---|---|---|
| 1801 | invalid printer name | Update the script; older versions passed `$null`, which PowerShell marshals as an empty string |
| 5 | access denied | Run PowerShell as administrator |
| 1722 | RPC server unavailable | `Start-Service Spooler` |

### "Cannot find type [D100.Spooler...]" or "A stale ... type is loaded"

A compiled type cannot be replaced inside a running PowerShell session. If you
ran an older copy of the script in the same window, close it and open a new
PowerShell window.

You can always add the form through the GUI instead:

```powershell
printui.exe /s /t1
```

Tick **Create a new form**, name it (for example `D100 100x150mm`), set **Units**
to *Metric*, enter the width and height, then **Save Form**. Select it
afterwards in *Printing preferences*.

### "This script must be run from an elevated PowerShell session"

Start PowerShell with **Run as administrator**. Only the printer, paper size
and uninstall scripts need this; the backend itself does not.

### `d100` is not recognised

The virtual environment is not active:

```powershell
.\.venv\Scripts\Activate.ps1
```

Or call it explicitly: `.\.venv\Scripts\python.exe -m d100 ports`.

### The scheduled task does not start the backend

```powershell
Get-ScheduledTaskInfo -TaskName 'D100 Print Backend' | Format-List
Get-Content "$env:LOCALAPPDATA\d100-windows\backend.log" -Tail 40
```

A common cause is a `-PythonW` path pointing at a virtual environment that no
longer exists. Re-register it:

```powershell
.\scripts\Install-D100Service.ps1 -PythonW "C:\full\path\.venv\Scripts\pythonw.exe"
```

---

## Getting more detail

```powershell
d100 --verbose serve
```

Debug logging shows the detected format, page geometry, packet counts and every
flow-control pause. The same output is always written to
`%LOCALAPPDATA%\d100-windows\d100.log`:

```powershell
Get-Content "$env:LOCALAPPDATA\d100-windows\d100.log" -Tail 40 -Wait
```

Combine it with `server.spool_dir` to keep the exact bytes Windows produced.
