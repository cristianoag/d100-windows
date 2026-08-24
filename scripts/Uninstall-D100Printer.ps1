<#
.SYNOPSIS
    Removes the "D100 Thermal" print queue and its port.

.EXAMPLE
    .\Uninstall-D100Printer.ps1
#>
[CmdletBinding()]
param(
    [string] $PrinterName = 'D100 Thermal',
    [string] $PortName    = 'D100_LOCAL',
    [switch] $RemoveDriver
)

$ErrorActionPreference = 'Stop'

$identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'This script must be run from an elevated PowerShell session.'
}

$printer = Get-Printer -Name $PrinterName -ErrorAction SilentlyContinue
if ($printer) {
    Get-PrintJob -PrinterName $PrinterName -ErrorAction SilentlyContinue |
        Remove-PrintJob -ErrorAction SilentlyContinue
    Write-Host "Removing print queue: $PrinterName"
    Remove-Printer -Name $PrinterName
}
else {
    Write-Host "Print queue not found: $PrinterName" -ForegroundColor DarkGray
}

if (Get-PrinterPort -Name $PortName -ErrorAction SilentlyContinue) {
    Write-Host "Removing port: $PortName"
    Remove-PrinterPort -Name $PortName
}

if ($RemoveDriver) {
    foreach ($name in 'Microsoft PWG Raster Class Driver', 'Microsoft PS Class Driver') {
        if (Get-PrinterDriver -Name $name -ErrorAction SilentlyContinue) {
            Write-Host "Removing driver: $name"
            Remove-PrinterDriver -Name $name -ErrorAction SilentlyContinue
        }
    }
}

Write-Host 'Done.' -ForegroundColor Green
