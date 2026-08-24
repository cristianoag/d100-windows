<#
.SYNOPSIS
    Lists or sets the page size of a print queue using its PrintTicket.

.DESCRIPTION
    Modern (v4) print drivers do not take page sizes from the DEVMODE enum that
    Set-PrintConfiguration uses, and most of them ignore server forms created
    with Add-D100PaperSize.ps1. The supported sizes come from the driver's
    PrintCapabilities and are selected through a PrintTicket.

    Run without -PageSize to list what the driver offers.

    Note: the in-box "Microsoft PWG Raster Class Driver" only offers Letter and
    A4. For label sizes bind the queue to "Microsoft Print To PDF", which offers
    NorthAmerica4x6 (101.6 x 152.4 mm) among others:

        .\Install-D100Printer.ps1 -DriverName 'Microsoft Print To PDF'

.EXAMPLE
    .\Set-D100PageSize.ps1
    Lists the page sizes the queue supports.

.EXAMPLE
    .\Set-D100PageSize.ps1 -PageSize NorthAmerica4x6
    Selects 4 x 6 inch as the default page size.
#>
[CmdletBinding()]
param(
    [string] $PrinterName = 'D100 Thermal',
    [string] $PageSize
)

$ErrorActionPreference = 'Stop'

# System.Printing lives in the Windows Desktop runtime, so run under Windows
# PowerShell when invoked from PowerShell 7.
if ($PSVersionTable.PSEdition -eq 'Core') {
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath,
                   '-PrinterName', $PrinterName)
    if ($PageSize) { $arguments += @('-PageSize', $PageSize) }
    & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" @arguments
    exit $LASTEXITCODE
}

Add-Type -AssemblyName System.Printing
Add-Type -AssemblyName ReachFramework

$server = New-Object System.Printing.LocalPrintServer
try {
    $queue = $server.GetPrintQueue($PrinterName)
}
catch {
    throw "Print queue not found: $PrinterName"
}

$capabilities = $queue.GetPrintCapabilities()
$supported = @($capabilities.PageMediaSizeCapability)

function Format-Size($size) {
    $w = if ($size.Width)  { [math]::Round($size.Width  / 96 * 25.4, 1) } else { '?' }
    $h = if ($size.Height) { [math]::Round($size.Height / 96 * 25.4, 1) } else { '?' }
    return '{0,-32} {1} x {2} mm' -f $size.PageMediaSizeName, $w, $h
}

if (-not $PageSize) {
    Write-Host "Queue  : $PrinterName"
    Write-Host "Driver : $($queue.QueueDriver.Name)"
    Write-Host "Current: $($queue.UserPrintTicket.PageMediaSize.PageMediaSizeName)"
    Write-Host "`nPage sizes this driver supports:`n"
    $supported | ForEach-Object { Write-Host "  $(Format-Size $_)" }
    if ($supported.Count -le 2) {
        Write-Host @"

Only $($supported.Count) sizes. This driver cannot do label-sized pages.
Rebind the queue to a driver that can:

    .\Install-D100Printer.ps1 -DriverName 'Microsoft Print To PDF'
    .\Set-D100PageSize.ps1 -PageSize NorthAmerica4x6
"@ -ForegroundColor Yellow
    }
    return
}

$match = $supported | Where-Object { $_.PageMediaSizeName -eq $PageSize }
if (-not $match) {
    throw ("'$PageSize' is not supported by $($queue.QueueDriver.Name). " +
           "Run the script without -PageSize to list the valid names.")
}

$ticket = $queue.UserPrintTicket
$ticket.PageMediaSize = New-Object System.Printing.PageMediaSize([System.Printing.PageMediaSizeName]::$PageSize)
$queue.UserPrintTicket = $ticket
$queue.Commit()

$queue = $server.GetPrintQueue($PrinterName)
$now = $queue.UserPrintTicket.PageMediaSize
if ($now.PageMediaSizeName -ne $PageSize) {
    throw "The driver did not accept '$PageSize' (it still reports '$($now.PageMediaSizeName)')."
}

Write-Host "Default page size for '$PrinterName' is now $(Format-Size $now)" -ForegroundColor Green
Write-Host "`nMatch the backend to it with:  d100 media 100x150"
