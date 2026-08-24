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

if (-not ('D100.Spooler' -as [type])) {
    Add-Type -Namespace D100 -Name Spooler -MemberDefinition @'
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

[DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern bool OpenPrinter(string pPrinterName, out IntPtr phPrinter, IntPtr pDefault);

[DllImport("winspool.drv", SetLastError = true)]
public static extern bool ClosePrinter(IntPtr hPrinter);

[DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "AddFormW")]
public static extern bool AddForm(IntPtr hPrinter, uint Level, ref FORM_INFO_1 pForm);

[DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "DeleteFormW")]
public static extern bool DeleteForm(IntPtr hPrinter, string pFormName);
'@
}

# FORM_INFO_1 dimensions are in thousandths of a millimetre.
function ToMicroMm([double] $mm) { return [int][Math]::Round($mm * 1000) }

$handle = [IntPtr]::Zero
if (-not [D100.Spooler]::OpenPrinter($null, [ref] $handle, [IntPtr]::Zero)) {
    throw "OpenPrinter failed on the local print server (error $([Runtime.InteropServices.Marshal]::GetLastWin32Error()))."
}

try {
    if ($Remove) {
        if ([D100.Spooler]::DeleteForm($handle, $FormName)) {
            Write-Host "Removed form: $FormName" -ForegroundColor Green
        }
        else {
            Write-Host "Form not found: $FormName" -ForegroundColor DarkGray
        }
        return
    }

    $form = New-Object D100.Spooler+FORM_INFO_1
    $form.Flags = 0                       # FORM_USER
    $form.pName = $FormName
    $form.Size  = New-Object D100.Spooler+SIZEL
    $form.Size.cx = ToMicroMm $WidthMm
    $form.Size.cy = ToMicroMm $HeightMm
    $form.ImageableArea = New-Object D100.Spooler+RECTL
    $form.ImageableArea.left   = ToMicroMm $MarginMm
    $form.ImageableArea.top    = ToMicroMm $MarginMm
    $form.ImageableArea.right  = ToMicroMm ($WidthMm  - $MarginMm)
    $form.ImageableArea.bottom = ToMicroMm ($HeightMm - $MarginMm)

    if (-not [D100.Spooler]::AddForm($handle, 1, [ref] $form)) {
        $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        if ($code -eq 1902) {          # ERROR_PRINTER_ALREADY_EXISTS / form exists
            Write-Host "Form already exists: $FormName" -ForegroundColor DarkGray
        }
        else {
            throw "AddForm failed (error $code)."
        }
    }
    else {
        Write-Host "Added form '$FormName' ($WidthMm x $HeightMm mm)." -ForegroundColor Green
    }
}
finally {
    [void][D100.Spooler]::ClosePrinter($handle)
}

if (Get-Printer -Name $PrinterName -ErrorAction SilentlyContinue) {
    try {
        Set-PrintConfiguration -PrinterName $PrinterName -PaperSize $FormName
        Write-Host "Default paper size for '$PrinterName' set to '$FormName'."
    }
    catch {
        Write-Warning ("Could not set the default paper size automatically. Open " +
                       "Printer properties > Preferences and pick '$FormName' manually. " +
                       "($($_.Exception.Message))")
    }
}

Write-Host "`nRestart the Print Spooler or sign out and in again if the new size is not offered yet."
