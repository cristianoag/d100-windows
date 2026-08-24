<#
.SYNOPSIS
    Stops and removes the D100 backend scheduled task.
#>
[CmdletBinding()]
param(
    [string] $TaskName = 'D100 Print Backend'
)

$ErrorActionPreference = 'Stop'

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task: $TaskName" -ForegroundColor Green
}
else {
    Write-Host "Scheduled task not found: $TaskName" -ForegroundColor DarkGray
}
