<#
.SYNOPSIS
    Registers a custom paper size (form) that matches the D100 label roll.

.DESCRIPTION
    Windows only offers the standard paper sizes to a class driver. Without a
    matching form every document is laid out for A4/Letter and then scaled down
    to the 864-dot printable width, which wastes paper and shrinks text.

    This script registers a server-level form using the Win32 AddForm API and
    then selects it as the default paper size for the D100 queue.

    Must be run from an elevated PowerShell session.

.PARAMETER WidthMm
    Paper width in millimetres. 864 dots at 200 dpi is 109.7 mm.

.PARAMETER HeightMm
    Label length in millimetres.

.EXAMPLE
    .\Add-D100PaperSize.ps1 -WidthMm 110 -HeightMm 150 -FormName 'D100 110x150mm'
#>
[CmdletBinding()]
param(
    [string] $FormName    = 'D100 Label 110x150mm',
    [double] $WidthMm     = 109.7,
    [double] $HeightMm    = 150,
    [double] $MarginMm    = 0,
    [string] $PrinterName = 'D100 Thermal',
    [switch] $Remove
)

$ErrorActionPreference = 'Stop'

$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'This script must be run from an elevated PowerShell session.'
}

# A compiled type cannot be replaced within a running PowerShell session, so the
# name carries a version. Bump it whenever the member definition below changes,
# otherwise a session that ran an older copy keeps the stale type.
$SpoolerTypeName = 'D100.SpoolerV2'

if (-not ($SpoolerTypeName -as [type])) {
    Add-Type -Namespace D100 -Name SpoolerV2 -MemberDefinition @'
[StructLayout(LayoutKind.Sequential)]
public struct SIZEL { public int cx; public int cy; }

[StructLayout(LayoutKind.Sequential)]
public struct RECTL { public int left; public int top; public int right; public int bottom; }

[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
public struct FORM_INFO_1 {
    public uint Flags;
    [MarshalAs(UnmanagedType.LPWStr)] public string pName;
    public SIZEL Size;
    public RECTL ImageableArea;
}

[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
public struct PRINTER_DEFAULTS {
    public IntPtr pDatatype;
    public IntPtr pDevMode;
    public uint DesiredAccess;
}

[DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "OpenPrinterW")]
public static extern bool OpenPrinter(string pPrinterName, out IntPtr phPrinter, ref PRINTER_DEFAULTS pDefault);

[DllImport("winspool.drv", SetLastError = true)]
public static extern bool ClosePrinter(IntPtr hPrinter);

[DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "AddFormW")]
public static extern bool AddForm(IntPtr hPrinter, uint Level, ref FORM_INFO_1 pForm);

[DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "DeleteFormW")]
public static extern bool DeleteForm(IntPtr hPrinter, string pFormName);
'@
}

$Spooler = [type] $SpoolerTypeName
if (-not $Spooler.GetMethod('OpenPrinter')) {
    throw "A stale '$SpoolerTypeName' is loaded. Close this PowerShell window and run the script in a new one."
}

function New-SpoolerStruct([string] $Name) {
    return [Activator]::CreateInstance(($SpoolerTypeName + '+' + $Name -as [type]))
}

# FORM_INFO_1 dimensions are in thousandths of a millimetre.
function ToMicroMm([double] $mm) { return [int][Math]::Round($mm * 1000) }

function Open-PrintServer {
    # SERVER_ALL_ACCESS: AddForm needs administer rights on the print server.
    $defaults = New-SpoolerStruct 'PRINTER_DEFAULTS'
    $defaults.pDatatype = [IntPtr]::Zero
    $defaults.pDevMode = [IntPtr]::Zero
    $defaults.DesiredAccess = 0xF0003

    # PowerShell marshals $null for a [string] parameter as an empty string,
    # which OpenPrinter rejects with 1801, so use [NullString]::Value.
    $names = @("\\$env:COMPUTERNAME", [NullString]::Value)
    $errors = @()
    foreach ($name in $names) {
        $handle = [IntPtr]::Zero
        if ($Spooler::OpenPrinter($name, [ref] $handle, [ref] $defaults)) {
            return $handle
        }
        $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        $label = if ($null -eq $name) { '<local server>' } else { $name }
        $errors += "$label -> $code ($(([ComponentModel.Win32Exception] $code).Message))"
    }
    throw @"
Could not open the local print server:
  $($errors -join "`n  ")

Add the paper size by hand instead:
  1. Run:  printui.exe /s /t1
  2. Tick 'Create a new form', name it '$FormName',
     set Units to Metric and Paper size to $WidthMm x $HeightMm mm,
     then click Save Form.
"@
}

$handle = Open-PrintServer

try {
    if ($Remove) {
        if ($Spooler::DeleteForm($handle, $FormName)) {
            Write-Host "Removed form: $FormName" -ForegroundColor Green
        }
        else {
            Write-Host "Form not found: $FormName" -ForegroundColor DarkGray
        }
        return
    }

    # Build the nested structs separately: assigning through a value-type
    # property ($form.Size.cx = ...) mutates a copy and is silently lost.
    $size = New-SpoolerStruct 'SIZEL'
    $size.cx = ToMicroMm $WidthMm
    $size.cy = ToMicroMm $HeightMm

    $area = New-SpoolerStruct 'RECTL'
    $area.left   = ToMicroMm $MarginMm
    $area.top    = ToMicroMm $MarginMm
    $area.right  = ToMicroMm ($WidthMm  - $MarginMm)
    $area.bottom = ToMicroMm ($HeightMm - $MarginMm)

    $form = New-SpoolerStruct 'FORM_INFO_1'
    $form.Flags = 0                       # FORM_USER
    $form.pName = $FormName
    $form.Size = $size
    $form.ImageableArea = $area

    if ($form.Size.cx -le 0 -or $form.Size.cy -le 0) {
        throw "Form size did not marshal correctly ($($form.Size.cx) x $($form.Size.cy))."
    }

    if (-not $Spooler::AddForm($handle, 1, [ref] $form)) {
        $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        if ($code -eq 80) {            # ERROR_FILE_EXISTS
            Write-Host "Form already exists: $FormName" -ForegroundColor DarkGray
        }
        else {
            $message = ([ComponentModel.Win32Exception] $code).Message
            throw "AddForm failed (error $code - $message)."
        }
    }
    else {
        Write-Host "Added form '$FormName' ($WidthMm x $HeightMm mm)." -ForegroundColor Green
    }
}
finally {
    [void]$Spooler::ClosePrinter($handle)
}

if (Get-Printer -Name $PrinterName -ErrorAction SilentlyContinue) {
    # Set-PrintConfiguration -PaperSize only accepts a fixed DEVMODE enum, so it
    # can never select a custom form. Report what the driver actually offers.
    $supported = @()
    try {
        Add-Type -AssemblyName System.Drawing
        $settings = New-Object System.Drawing.Printing.PrinterSettings
        $settings.PrinterName = $PrinterName
        if ($settings.IsValid) { $supported = @($settings.PaperSizes | ForEach-Object { $_.PaperName }) }
    }
    catch { }

    if ($supported -contains $FormName) {
        Write-Host "`n'$PrinterName' offers the new size. Select it in Printer properties > Preferences."
    }
    else {
        Write-Warning @"
'$PrinterName' does not offer '$FormName'.

Its driver only exposes: $($supported -join ', ')

Server forms are ignored by the in-box PWG Raster class driver. To get a
label-sized page, rebind the queue to a driver that has one built in:

    .\Install-D100Printer.ps1 -DriverName 'Microsoft Print To PDF'
    .\Set-D100PageSize.ps1 -PageSize NorthAmerica4x6      # 101.6 x 152.4 mm
"@
    }
}

Write-Host "`nRestart the Print Spooler or sign out and in again if the new size is not offered yet."
