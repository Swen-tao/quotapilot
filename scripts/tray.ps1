# QuotaPilot Windows System Tray Companion (Zero third-party dependencies, PowerShell 5.1)
param(
    [int]$Port = 8765,
    [string]$Launcher = ''
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$root = Split-Path -Parent $PSScriptRoot
$url = "http://127.0.0.1:$Port"
$serverProc = $null

function Test-ServerUp {
    try {
        $req = [System.Net.WebRequest]::Create("$url/api/dashboard")
        $req.Timeout = 1200
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch { return $false }
}

if (-not (Test-ServerUp)) {
    $localLauncher = if ($Launcher) { $Launcher } else { Join-Path $root 'data\run-server-local.ps1' }
    if (Test-Path -LiteralPath $localLauncher) {
        $serverProc = Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$localLauncher`" -Port $Port" -WindowStyle Hidden -PassThru
    } else {
        $python = (Get-Command python.exe -ErrorAction Stop).Source
        $env:PYTHONPATH = Join-Path $root 'src'
        $serverProc = Start-Process -FilePath $python -ArgumentList "-B -m quotapilot serve --port $Port" -WorkingDirectory $root -WindowStyle Hidden -PassThru
    }
}

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = [System.Drawing.SystemIcons]::Application
$tray.Text = "QuotaPilot ($url)"
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip

$openItem = $menu.Items.Add('打开 QuotaPilot 驾驶舱')
$openItem.Add_Click({ Start-Process $url })

$refreshItem = $menu.Items.Add('立即刷新全部额度')
$refreshItem.Add_Click({
    try {
        Invoke-RestMethod -Method Post -Uri "$url/api/refresh" -ContentType 'application/json' -Body '{}' -TimeoutSec 20 | Out-Null
        $tray.ShowBalloonTip(2500, 'QuotaPilot', '已完成一轮实时额度刷新。', [System.Windows.Forms.ToolTipIcon]::Info)
    } catch {
        $tray.ShowBalloonTip(3000, 'QuotaPilot', '刷新失败，请检查本地服务状态。', [System.Windows.Forms.ToolTipIcon]::Warning)
    }
})

$menu.Items.Add('-') | Out-Null

$exitItem = $menu.Items.Add('退出 QuotaPilot')
$exitItem.Add_Click({
    $tray.Visible = $false
    $tray.Dispose()
    if ($serverProc -and -not $serverProc.HasExited) {
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
    [System.Windows.Forms.Application]::Exit()
})

$tray.ContextMenuStrip = $menu
$tray.Add_DoubleClick({ Start-Process $url })
$tray.ShowBalloonTip(2500, 'QuotaPilot', "算力监控台已在后台运行 ($url)", [System.Windows.Forms.ToolTipIcon]::Info)

[System.Windows.Forms.Application]::Run()
