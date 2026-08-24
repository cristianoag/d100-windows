<#
.SYNOPSIS
    Registers the D100 backend as a scheduled task that starts at logon.

.DESCRIPTION
    The backend must be running for the print queue to accept jobs. This script
    creates a hidden scheduled task that runs "pythonw -m d100 serve" whenever
    the current user signs in, and starts it immediately.

    A scheduled task is used instead of a Windows service because the Bluetooth
    outgoing COM port belongs to the interactive user's Bluetooth pairing.

.PARAMETER PythonW
    Path to pythonw.exe. Defaults to the pythonw.exe of the virtual environment
    in the repository root, then to whatever is on PATH.

.EXAMPLE
    .\Install-D100Service.ps1

.EXAMPLE
    .\Install-D100Service.ps1 -PythonW C:\tools\d100\.venv\Scripts\pythonw.exe
#>
[CmdletBinding()]
param(
    [string] $TaskName = 'D100 Print Backend',
    [string] $PythonW,
    [string] $LogFile = "$env:LOCALAPPDATA\d100-windows\backend.log"
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot

if (-not $PythonW) {
    $candidate = Join-Path $repoRoot '.venv\Scripts\pythonw.exe'
    if (Test-Path $candidate) {
        $PythonW = $candidate
    }
    else {
        $found = Get-Command pythonw.exe -ErrorAction SilentlyContinue
        if (-not $found) { throw 'pythonw.exe not found. Pass -PythonW <path>.' }
        $PythonW = $found.Source
    }
}

if (-not (Test-Path $PythonW)) { throw "pythonw.exe not found at: $PythonW" }

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LogFile) | Out-Null

# pythonw has no console, so route stdout/stderr to a log file via cmd.
$arguments = "/c `"`"$PythonW`" -m d100 serve >> `"$LogFile`" 2>&1`""

$action    = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\cmd.exe" -Argument $arguments -WorkingDirectory $repoRoot
$trigger   = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                                          -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
                                          -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Write-Host "Replacing existing task: $TaskName"
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
                       -Settings $settings -Principal $principal `
                       -Description 'Receives Windows print jobs on 127.0.0.1:9100 and forwards them to the D100 over Bluetooth.' | Out-Null

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 2

Write-Host "`nTask registered and started." -ForegroundColor Green
Get-ScheduledTask -TaskName $TaskName | Format-List TaskName, State
Write-Host "Log file: $LogFile"
