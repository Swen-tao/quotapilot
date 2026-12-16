[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Uninstall,
    [switch]$Send,
    [switch]$Run,
    [string]$At = '21:30',
    [string]$Python = (Get-Command python.exe -ErrorAction Stop).Source
)
$ErrorActionPreference = 'Stop'
$taskName = 'QuotaPilot-Nightly'
$root = Split-Path -Parent $PSScriptRoot
$time = [DateTime]::ParseExact($At, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture)
if ($Uninstall) {
    if ($DryRun) { Write-Output "DryRun: Unregister $taskName"; return }
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    return
}
if ($Run) {
    Set-Location -LiteralPath $root
    $env:PYTHONPATH = Join-Path $root 'src'
    $mode = if ($Send -and !$DryRun) { '--send' } else { '--dry-run' }
    & $Python -B -m quotapilot digest --refresh $mode
    $daily = $LASTEXITCODE
    & $Python -B -m quotapilot digest --urgent $mode
    exit ([Math]::Max($daily, $LASTEXITCODE))
}
$arguments = '-NoProfile -NonInteractive -File "{0}" -Run -Python "{1}"' -f $PSCommandPath, $Python
if ($Send) { $arguments += ' -Send' }
if ($DryRun) {
    Write-Output "DryRun: Register $taskName daily $At (local) $arguments"
    return
}
# Task Scheduler 使用宿主的本地时区，日报幂等键按北京时间生成。
$action = New-ScheduledTaskAction -Execute (Join-Path $PSHOME 'powershell.exe') -Argument $arguments -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $time
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Description 'QuotaPilot 每日额度体检及重置预警' -Force
