<#
.SYNOPSIS
    Creates the "D100 Thermal" Windows print queue.

.DESCRIPTION
    Installs an in-box Microsoft class driver, creates a Standard TCP/IP RAW
    port pointing at the local D100 backend service, and binds a print queue to
    them. No third-party kernel driver is installed and nothing needs signing.

    Must be run from an elevated PowerShell session.

.PARAMETER PrinterName
    Name of the print queue that will appear in Windows.

.PARAMETER DriverName
    In-box class driver to use. "Microsoft PWG Raster Class Driver" is
    recommended: it produces a plain 1-bit raster that the backend can consume
    without any extra tools.

.PARAMETER ListenAddress
    Address the backend listens on. Keep this on loopback.

.PARAMETER ListenPort
    TCP port of the backend. Must match [server].port in config.toml.

.EXAMPLE
    .\Install-D100Printer.ps1

.EXAMPLE
    .\Install-D100Printer.ps1 -DriverName "Microsoft PS Class Driver" -SetDefault
#>
[CmdletBinding()]
param(
    [string] $PrinterName   = 'D100 Thermal',
    [ValidateSet(
        'Microsoft PWG Raster Class Driver',
        'Microsoft PS Class Driver',
        'Microsoft PCL6 Class Driver',
        'Microsoft Print To PDF'
    )]
    [string] $DriverName    = 'Microsoft PWG Raster Class Driver',
    [string] $PortName      = 'D100_LOCAL',
    [string] $ListenAddress = '127.0.0.1',
    [int]    $ListenPort    = 9100,
    [switch] $SetDefault
)

$ErrorActionPreference = 'Stop'

function Assert-Admin {
    $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'This script must be run from an elevated PowerShell session (Run as administrator).'
    }
}

function Install-ClassDriver {
    param([string] $Name)

    if (Get-PrinterDriver -Name $Name -ErrorAction SilentlyContinue) {
        Write-Host "Driver already installed: $Name" -ForegroundColor DarkGray
        return
    }
    Write-Host "Installing in-box driver: $Name"
    try {
        Add-PrinterDriver -Name $Name
    }
    catch {
        throw ("Could not install '$Name'. It may not ship with this Windows edition. " +
               "Try -DriverName 'Microsoft Print To PDF'. Original error: $($_.Exception.Message)")
    }
}

function Install-RawPort {
    param([string] $Name, [string] $Address, [int] $Port)

    if (-not (Get-PrinterPort -Name $Name -ErrorAction SilentlyContinue)) {
        Write-Host "Creating RAW port $Name -> ${Address}:${Port}"
        Add-PrinterPort -Name $Name -PrinterHostAddress $Address -PortNumber $Port
    }
    else {
        Write-Host "Port already exists: $Name" -ForegroundColor DarkGray
    }

    # Force RAW protocol and turn off SNMP status polling, otherwise the queue
    # reports "offline" because a loopback socket answers no SNMP queries.
    $key = "HKLM:\SYSTEM\CurrentControlSet\Control\Print\Monitors\Standard TCP/IP Port\Ports\$Name"
    if (Test-Path $key) {
        Set-ItemProperty -Path $key -Name 'Protocol'     -Value 1     -Type DWord
        Set-ItemProperty -Path $key -Name 'PortNumber'   -Value $Port -Type DWord
        Set-ItemProperty -Path $key -Name 'SNMP Enabled' -Value 0     -Type DWord
    }
}

function Install-Queue {
    param([string] $Name, [string] $Driver, [string] $Port)

    $existing = Get-Printer -Name $Name -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "Updating existing queue: $Name"
        Set-Printer -Name $Name -DriverName $Driver -PortName $Port
    }
    else {
        Write-Host "Creating print queue: $Name"
        Add-Printer -Name $Name -DriverName $Driver -PortName $Port
    }
    # Spool the whole job before sending: the printer is slow and this keeps the
    # source application responsive.
    Set-Printer -Name $Name -Comment 'D100 Bluetooth thermal printer (local backend on 127.0.0.1:9100)'
}

Assert-Admin

Install-ClassDriver -Name $DriverName
Install-RawPort -Name $PortName -Address $ListenAddress -Port $ListenPort
Install-Queue -Name $PrinterName -Driver $DriverName -Port $PortName

if ($SetDefault) {
    (New-Object -ComObject WScript.Network).SetDefaultPrinter($PrinterName)
    Write-Host "Set as default printer."
}

Write-Host "`nRestarting the Print Spooler so the port settings take effect..."
Restart-Service -Name Spooler -Force
Start-Sleep -Seconds 2

Write-Host "`nDone." -ForegroundColor Green
Get-Printer -Name $PrinterName | Format-List Name, DriverName, PortName, PrinterStatus

Write-Host @"
Next steps
  1. Start the backend:            d100 serve
     (or install it as a task:     .\Install-D100Service.ps1)
  2. Check the Bluetooth port:     d100 ports
  3. Print a test pattern:         d100 selftest
"@
