# QuotaPilot Windows System Tray & Mini HUD Companion (Zero third-party dependencies, PowerShell 5.1)
param(
    [int]$Port = 8765,
    [string]$Launcher = '',
    [switch]$NoSpawnServer
)
$ErrorActionPreference = 'Stop'

# Single-instance guard so logon task and manual launch never duplicate tray icons.
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\QuotaPilotTrayCompanion_$Port", [ref]$createdNew)
if (-not $createdNew) {
    exit 0
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class QpNativeIcon {
    [DllImport("user32.dll", CharSet = CharSet.Auto)]
    public static extern bool DestroyIcon(IntPtr handle);
}
"@

$root = Split-Path -Parent $PSScriptRoot
$url = "http://127.0.0.1:$Port"
$serverProc = $null
$script:lastDeactivated = [DateTime]::MinValue
$script:currentIconHandle = [IntPtr]::Zero
$script:lastStatusKey = ''
$script:refreshRunspace = $null
$script:refreshAsync = $null
$script:refreshPS = $null

function Test-ServerUp {
    try {
        $req = [System.Net.WebRequest]::Create("$url/api/dashboard")
        $req.Timeout = 1200
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch { return $false }
}

function Find-AppBrowser {
    $candidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    return $null
}

function Open-DashboardApp {
    $browser = Find-AppBrowser
    if ($browser) {
        Start-Process -FilePath $browser -ArgumentList "--app=$url", "--window-size=1360,880"
    } else {
        Start-Process $url
    }
}

function Get-StatusHex([string]$status) {
    switch ($status) {
        'surge_alert'  { return '#F59E0B' }
        'renewal_soon' { return '#818CF8' }
        'tight'        { return '#EF4444' }
        'offline'      { return '#EF4444' }
        'surplus'      { return '#14B8A6' }
        'healthy'      { return '#14B8A6' }
        default        { return '#6E8098' }
    }
}

function Get-StatusLabel([string]$status) {
    switch ($status) {
        'surge_alert'  { return '紧急冲刺' }
        'renewal_soon' { return '即将续费' }
        'tight'        { return '偏紧' }
        'surplus'      { return '富余' }
        'healthy'      { return '健康' }
        'offline'      { return '服务离线' }
        default        { return '待校准' }
    }
}

function New-StatusTrayIcon([string]$hexColor) {
    $bmp = New-Object System.Drawing.Bitmap 32, 32
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)

    $bgBrush = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, 13, 19, 28))
    $g.FillEllipse($bgBrush, 1, 1, 30, 30)

    $accent = [System.Drawing.ColorTranslator]::FromHtml($hexColor)
    $ringPen = New-Object System.Drawing.Pen $accent, 3.2
    $ringPen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
    $ringPen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
    $g.DrawArc($ringPen, 4, 4, 24, 24, -125, 290)

    $dimPen = New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(140, 40, 53, 70)), 1.5
    $g.DrawEllipse($dimPen, 9, 9, 14, 14)

    $coreBrush = New-Object System.Drawing.SolidBrush $accent
    $g.FillEllipse($coreBrush, 12, 12, 8, 8)

    $g.Dispose()
    $bgBrush.Dispose()
    $ringPen.Dispose()
    $dimPen.Dispose()
    $coreBrush.Dispose()

    $hIcon = $bmp.GetHicon()
    $bmp.Dispose()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon)
    return @{ Icon = $icon; Handle = $hIcon }
}

function Set-TrayStatusIcon([string]$status) {
    if ($script:lastStatusKey -eq $status) { return }
    $hex = Get-StatusHex $status
    $made = New-StatusTrayIcon $hex
    $oldHandle = $script:currentIconHandle
    $tray.Icon = $made.Icon
    $script:currentIconHandle = $made.Handle
    $script:lastStatusKey = $status
    if ($oldHandle -ne [IntPtr]::Zero) {
        [void][QpNativeIcon]::DestroyIcon($oldHandle)
    }
}

function Get-ShortName([string]$name) {
    if ($name -match 'Codex.*周') { return 'Codex' }
    if ($name -match 'Grok') { return 'Grok' }
    if ($name -match 'Gemini.*5h') { return 'AGY 5h' }
    if ($name -match 'Gemini.*周') { return 'AGY 周' }
    if ($name -match 'DeepSeek.*现金') { return 'DS 现金' }
    if ($name -match 'DeepSeek.*赠') { return 'DS 赠额' }
    if ($name -match 'Antigravity.*轮') { return 'AGY 轮次' }
    if ($name -match 'Codex.*轮') { return 'Codex 轮次' }
    if ($name.Length -gt 12) { return $name.Substring(0, 12) }
    return $name
}

function Format-Countdown([string]$isoDate) {
    if (-not $isoDate) { return '' }
    try {
        $target = [DateTimeOffset]::Parse($isoDate)
        $diff = $target - [DateTimeOffset]::Now
        if ($diff.TotalSeconds -le 0) { return '已到期' }
        if ($diff.TotalDays -ge 1) { return ('{0}d {1:D2}h' -f [int][Math]::Floor($diff.TotalDays), $diff.Hours) }
        if ($diff.TotalHours -ge 1) { return ('{0:D2}h {1:D2}m' -f [int][Math]::Floor($diff.TotalHours), $diff.Minutes) }
        return ('{0}m' -f [Math]::Max(1, [int][Math]::Ceiling($diff.TotalMinutes)))
    } catch { return '' }
}

function Format-PoolValue($pool) {
    if ($pool.status -eq 'stale_unknown') { return '待校准' }
    if ($null -ne $pool.remaining_pct -and $pool.unit -eq '%') {
        return ('{0:0.#}%' -f [double]$pool.remaining_pct)
    }
    if ($null -ne $pool.remaining) {
        if ($pool.unit -eq 'CNY') { return ('¥{0}' -f $pool.remaining) }
        if ($pool.unit -eq 'USD') { return ('${0}' -f $pool.remaining) }
        if ($pool.unit -eq 'rounds' -and $pool.limit) { return ('{0}/{1}' -f $pool.remaining, $pool.limit) }
        return ('{0} {1}' -f $pool.remaining, $pool.unit)
    }
    return '—'
}

function Fetch-Dashboard {
    try {
        $raw = Invoke-WebRequest -Uri "$url/api/dashboard" -UseBasicParsing -TimeoutSec 3
        $utf8 = [System.Text.Encoding]::UTF8.GetString($raw.RawContentStream.ToArray())
        return $utf8 | ConvertFrom-Json
    } catch {
        return $null
    }
}

# Optionally auto-start local server when run standalone without Task Scheduler.
if (-not $NoSpawnServer -and -not (Test-ServerUp)) {
    $localLauncher = if ($Launcher) { $Launcher } else { Join-Path $root 'data\run-server-local.ps1' }
    if (Test-Path -LiteralPath $localLauncher) {
        $serverProc = Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$localLauncher`" -Port $Port" -WindowStyle Hidden -PassThru
    } else {
        $python = (Get-Command python.exe -ErrorAction Stop).Source
        $env:PYTHONPATH = Join-Path $root 'src'
        $serverProc = Start-Process -FilePath $python -ArgumentList "-B -m quotapilot serve --port $Port" -WorkingDirectory $root -WindowStyle Hidden -PassThru
    }
}

# Build WPF frameless Mini HUD popup window.
$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="QuotaPilot Mini HUD"
        Width="372" SizeToContent="Height" MaxHeight="560"
        WindowStyle="None" AllowsTransparency="True" Background="Transparent"
        Topmost="True" ShowInTaskbar="False" ResizeMode="NoResize">
    <Border Margin="10" CornerRadius="10" Background="#F5141C27" BorderBrush="#283546" BorderThickness="1">
        <Border.Effect>
            <DropShadowEffect BlurRadius="16" ShadowDepth="4" Color="#000000" Opacity="0.45"/>
        </Border.Effect>
        <StackPanel Margin="16,14,16,14">
            <DockPanel LastChildFill="True" Margin="0,0,0,10">
                <Button x:Name="BtnClose" DockPanel.Dock="Right" Content="✕" Width="24" Height="24"
                        Background="Transparent" Foreground="#94A3B8" BorderThickness="0"
                        FontSize="12" Cursor="Hand" VerticalAlignment="Center"/>
                <Border x:Name="StatusPill" DockPanel.Dock="Right" CornerRadius="5" Padding="7,2" Margin="0,0,8,0"
                        Background="#1E14B8A6" BorderBrush="#4414B8A6" BorderThickness="1" VerticalAlignment="Center">
                    <TextBlock x:Name="StatusText" Text="连接中" Foreground="#14B8A6" FontSize="11" FontWeight="SemiBold"/>
                </Border>
                <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Ellipse x:Name="LogoDot" Width="8" Height="8" Fill="#14B8A6" Margin="0,0,8,0"/>
                    <TextBlock Text="QuotaPilot" Foreground="#E6EDF5" FontSize="15.5" FontWeight="SemiBold"/>
                    <TextBlock Text=" HUD" Foreground="#6E8098" FontSize="11" FontWeight="SemiBold" Margin="2,2,0,0"/>
                </StackPanel>
            </DockPanel>

            <Border x:Name="AlertBanner" Visibility="Collapsed" CornerRadius="6" Padding="10,7" Margin="0,0,0,10"
                    Background="#1BF59E0B" BorderBrush="#F59E0B" BorderThickness="3,1,1,1">
                <TextBlock x:Name="AlertText" Foreground="#FDE68A" FontSize="12" TextTrimming="CharacterEllipsis"/>
            </Border>

            <StackPanel x:Name="PoolList" Margin="0,0,0,8"/>

            <Border x:Name="GuardBox" Visibility="Collapsed" CornerRadius="6" Padding="9,6" Margin="0,2,0,10"
                    Background="#1B2533" BorderBrush="#283546" BorderThickness="1">
                <TextBlock x:Name="GuardText" Foreground="#94A3B8" FontSize="11" TextTrimming="CharacterEllipsis"/>
            </Border>

            <Border BorderBrush="#283546" BorderThickness="0,1,0,0" Padding="0,10,0,0">
                <DockPanel LastChildFill="True">
                    <Button x:Name="BtnOpen" DockPanel.Dock="Right" Content="打开配额台" Padding="12,6" Margin="8,0,0,0"
                            Background="#3B82F6" Foreground="#08121F" BorderBrush="#3B82F6" BorderThickness="1"
                            FontSize="12" FontWeight="SemiBold" Cursor="Hand"/>
                    <Button x:Name="BtnRefresh" DockPanel.Dock="Right" Content="刷新" Padding="11,6"
                            Background="#1B2533" Foreground="#E6EDF5" BorderBrush="#283546" BorderThickness="1"
                            FontSize="12" Cursor="Hand"/>
                    <TextBlock x:Name="UpdatedText" Text="正在读取..." Foreground="#6E8098" FontSize="11" VerticalAlignment="Center"/>
                </DockPanel>
            </Border>
        </StackPanel>
    </Border>
</Window>
"@

$reader = New-Object System.Xml.XmlNodeReader ([xml]$xaml)
$hud = [Windows.Markup.XamlReader]::Load($reader)
$btnClose   = $hud.FindName('BtnClose')
$statusPill = $hud.FindName('StatusPill')
$statusText = $hud.FindName('StatusText')
$logoDot    = $hud.FindName('LogoDot')
$alertBox   = $hud.FindName('AlertBanner')
$alertText  = $hud.FindName('AlertText')
$poolList   = $hud.FindName('PoolList')
$guardBox   = $hud.FindName('GuardBox')
$guardText  = $hud.FindName('GuardText')
$btnOpen    = $hud.FindName('BtnOpen')
$btnRefresh = $hud.FindName('BtnRefresh')
$updatedTxt = $hud.FindName('UpdatedText')

function New-ColorBrush([string]$hex, [byte]$alpha = 255) {
    $c = [System.Drawing.ColorTranslator]::FromHtml($hex)
    return New-Object System.Windows.Media.SolidColorBrush ([System.Windows.Media.Color]::FromArgb($alpha, $c.R, $c.G, $c.B))
}

function Add-PoolRow($pool) {
    $hex = Get-StatusHex ([string]$pool.status)
    $row = New-Object System.Windows.Controls.StackPanel
    $row.Margin = New-Object System.Windows.Thickness(0, 0, 0, 8)

    $top = New-Object System.Windows.Controls.DockPanel
    $valTxt = New-Object System.Windows.Controls.TextBlock
    $valTxt.Text = Format-PoolValue $pool
    $valTxt.Foreground = New-ColorBrush $hex
    $valTxt.FontFamily = New-Object System.Windows.Media.FontFamily('Cascadia Mono, Consolas, Segoe UI')
    $valTxt.FontSize = 14
    $valTxt.FontWeight = [System.Windows.FontWeights]::Bold
    [System.Windows.Controls.DockPanel]::SetDock($valTxt, [System.Windows.Controls.Dock]::Right)
    [void]$top.Children.Add($valTxt)

    $nameTxt = New-Object System.Windows.Controls.TextBlock
    $nameTxt.Text = [string]$pool.name
    $nameTxt.Foreground = New-ColorBrush '#E6EDF5'
    $nameTxt.FontSize = 12.5
    $nameTxt.FontWeight = [System.Windows.FontWeights]::SemiBold
    $nameTxt.TextTrimming = [System.Windows.TextTrimming]::CharacterEllipsis
    [void]$top.Children.Add($nameTxt)
    [void]$row.Children.Add($top)

    $track = New-Object System.Windows.Controls.Grid
    $track.Height = 8
    $track.Margin = New-Object System.Windows.Thickness(0, 5, 0, 3)
    $bgBar = New-Object System.Windows.Controls.Border
    $bgBar.CornerRadius = New-Object System.Windows.CornerRadius(2)
    $bgBar.Background = New-ColorBrush '#283546'
    [void]$track.Children.Add($bgBar)

    $pct = 0.0
    if ($null -ne $pool.remaining_pct) {
        $pct = [Math]::Max(0.0, [Math]::Min(100.0, [double]$pool.remaining_pct))
    } elseif ($null -ne $pool.remaining -and [double]$pool.remaining -gt 0) {
        $pct = 100.0
    } elseif ($pool.status -ne 'stale_unknown') {
        $pct = 6.0
    }
    $fillCol = New-Object System.Windows.Controls.ColumnDefinition
    $fillCol.Width = New-Object System.Windows.GridLength($pct, [System.Windows.GridUnitType]::Star)
    $restCol = New-Object System.Windows.Controls.ColumnDefinition
    $restCol.Width = New-Object System.Windows.GridLength([Math]::Max(0.001, 100.0 - $pct), [System.Windows.GridUnitType]::Star)
    $barGrid = New-Object System.Windows.Controls.Grid
    [void]$barGrid.ColumnDefinitions.Add($fillCol)
    [void]$barGrid.ColumnDefinitions.Add($restCol)
    $fillBar = New-Object System.Windows.Controls.Border
    $fillBar.CornerRadius = New-Object System.Windows.CornerRadius(2)
    $fillBar.Background = New-ColorBrush $hex
    [System.Windows.Controls.Grid]::SetColumn($fillBar, 0)
    [void]$barGrid.Children.Add($fillBar)
    [void]$track.Children.Add($barGrid)

    # Dual-cursor time-left marker matching the web matrix burn bar.
    if ($null -ne $pool.remaining_pct -and $null -ne $pool.elapsed_pct) {
        $timeLeft = [Math]::Max(0.0, [Math]::Min(100.0, 100.0 - [double]$pool.elapsed_pct))
        $cLeft = New-Object System.Windows.Controls.ColumnDefinition
        $cLeft.Width = New-Object System.Windows.GridLength($timeLeft, [System.Windows.GridUnitType]::Star)
        $cRight = New-Object System.Windows.Controls.ColumnDefinition
        $cRight.Width = New-Object System.Windows.GridLength([Math]::Max(0.001, 100.0 - $timeLeft), [System.Windows.GridUnitType]::Star)
        $cGrid = New-Object System.Windows.Controls.Grid
        $cGrid.Margin = New-Object System.Windows.Thickness(0, -2, 0, -2)
        [void]$cGrid.ColumnDefinitions.Add($cLeft)
        [void]$cGrid.ColumnDefinitions.Add($cRight)
        $cursor = New-Object System.Windows.Controls.Border
        $cursor.Width = 2
        $cursor.HorizontalAlignment = [System.Windows.HorizontalAlignment]::Right
        $cursor.Background = New-ColorBrush '#E6EDF5'
        [System.Windows.Controls.Grid]::SetColumn($cursor, 0)
        [void]$cGrid.Children.Add($cursor)
        [void]$track.Children.Add($cGrid)
    }
    [void]$row.Children.Add($track)

    $metaParts = @()
    $metaParts += (Get-StatusLabel ([string]$pool.status))
    if ($pool.deadline) {
        $cd = Format-Countdown ([string]$pool.deadline)
        if ($cd) { $metaParts += "重置 $cd" }
    }
    if ($pool.off_peak -and $pool.off_peak.active) { $metaParts += '半价窗' }
    if ($pool.reset_credits) { $metaParts += "重置卡×$($pool.reset_credits)" }
    $metaTxt = New-Object System.Windows.Controls.TextBlock
    $metaTxt.Text = ($metaParts -join ' · ')
    $metaTxt.Foreground = New-ColorBrush '#94A3B8'
    $metaTxt.FontSize = 10.5
    [void]$row.Children.Add($metaTxt)

    [void]$poolList.Children.Add($row)
}

function Update-HudAndTray {
    $data = Fetch-Dashboard
    if (-not $data) {
        Set-TrayStatusIcon 'offline'
        $tray.Text = 'QuotaPilot (离线)'
        $statusText.Text = '服务离线'
        $statusText.Foreground = New-ColorBrush '#EF4444'
        $statusPill.Background = New-ColorBrush '#EF4444' 30
        $statusPill.BorderBrush = New-ColorBrush '#EF4444' 90
        $logoDot.Fill = New-ColorBrush '#EF4444'
        $alertBox.Visibility = [System.Windows.Visibility]::Collapsed
        $guardBox.Visibility = [System.Windows.Visibility]::Collapsed
        $poolList.Children.Clear()
        $msg = New-Object System.Windows.Controls.TextBlock
        $msg.Text = "无法连接 $url，请检查 QuotaPilot-Server 计划任务。"
        $msg.Foreground = New-ColorBrush '#94A3B8'
        $msg.FontSize = 12
        $msg.TextWrapping = [System.Windows.TextWrapping]::Wrap
        [void]$poolList.Children.Add($msg)
        $updatedTxt.Text = '连接失败'
        return
    }

    $overall = [string]$data.status
    $overallHex = Get-StatusHex $overall
    Set-TrayStatusIcon $overall
    $statusText.Text = Get-StatusLabel $overall
    $statusText.Foreground = New-ColorBrush $overallHex
    $statusPill.Background = New-ColorBrush $overallHex 32
    $statusPill.BorderBrush = New-ColorBrush $overallHex 90
    $logoDot.Fill = New-ColorBrush $overallHex

    # Hover tooltip (strictly capped <= 63 chars for WinForms NotifyIcon safety).
    $tipItems = @()
    foreach ($p in $data.pools) {
        if ($p.status -eq 'stale_unknown' -or $p.kind -eq 'local_guardrail') { continue }
        $tipItems += ('{0} {1}' -f (Get-ShortName ([string]$p.name)), (Format-PoolValue $p))
    }
    $tip = if ($tipItems.Count) { $tipItems -join ' | ' } else { "QuotaPilot ($url)" }
    if ($tip.Length -gt 63) { $tip = $tip.Substring(0, 62) + '…' }
    $tray.Text = $tip

    # Radar / surge alert banner.
    $topAlert = $null
    if ($data.radar -and $data.radar.events -and $data.radar.events.Count -gt 0) {
        $topAlert = $data.radar.events[0]
    } elseif ($data.alerts -and $data.alerts.Count -gt 0) {
        $topAlert = $data.alerts | Where-Object { $_.source -ne 'window' } | Select-Object -First 1
    }
    if ($topAlert) {
        $cd = Format-Countdown ([string]$topAlert.at)
        $feedLabel = if ($topAlert.feed) { $topAlert.feed } else { $topAlert.provider }
        $alertText.Text = "⚡ 即将重置 · $feedLabel · $($topAlert.title)" + $(if ($cd) { " ($cd)" } else { '' })
        $alertBox.Visibility = [System.Windows.Visibility]::Visible
    } else {
        $alertBox.Visibility = [System.Windows.Visibility]::Collapsed
    }

    # Active pool rows (subscriptions first, then API balances).
    $poolList.Children.Clear()
    $subs = @($data.pools | Where-Object { $_.kind -eq 'subscription' -and $_.status -ne 'stale_unknown' })
    $funds = @($data.pools | Where-Object { ($_.kind -eq 'api_cash' -or $_.kind -eq 'expiring_grant') -and $_.status -ne 'stale_unknown' })
    foreach ($p in ($subs + $funds)) {
        Add-PoolRow $p
    }
    if ($subs.Count -eq 0 -and $funds.Count -eq 0) {
        $empty = New-Object System.Windows.Controls.TextBlock
        $empty.Text = '暂无有效读数，请打开配额台校准。'
        $empty.Foreground = New-ColorBrush '#6E8098'
        $empty.FontSize = 12
        [void]$poolList.Children.Add($empty)
    }

    # Compact local guardrail summary.
    $guards = @($data.pools | Where-Object { $_.kind -eq 'local_guardrail' -and $_.status -ne 'stale_unknown' })
    $standbyCount = @($data.pools | Where-Object { $_.status -eq 'stale_unknown' }).Count
    $footNotes = @()
    if ($guards.Count -gt 0) {
        $gParts = @($guards | ForEach-Object { '{0} {1}' -f (Get-ShortName ([string]$_.name)), (Format-PoolValue $_) })
        $footNotes += ('安全阀：' + ($gParts -join ' · '))
    }
    if ($standbyCount -gt 0) { $footNotes += "待校准 $standbyCount 项" }
    if ($footNotes.Count -gt 0) {
        $guardText.Text = $footNotes -join '  |  '
        $guardBox.Visibility = [System.Windows.Visibility]::Visible
    } else {
        $guardBox.Visibility = [System.Windows.Visibility]::Collapsed
    }

    if ($data.refreshed_at) {
        try {
            $rt = [DateTimeOffset]::Parse([string]$data.refreshed_at).ToLocalTime()
            $updatedTxt.Text = '上次刷新 ' + $rt.ToString('HH:mm')
        } catch {
            $updatedTxt.Text = '已连接'
        }
    } else {
        $updatedTxt.Text = '已连接'
    }
}

function Show-Hud {
    Update-HudAndTray
    $wa = [System.Windows.SystemParameters]::WorkArea
    $hud.UpdateLayout()
    $hud.Left = $wa.Right - $hud.ActualWidth - 10
    $hud.Top = $wa.Bottom - $hud.ActualHeight - 8
    $hud.Show()
    [void]$hud.Activate()
}

function Start-AsyncRefresh {
    if ($script:refreshAsync -and -not $script:refreshAsync.IsCompleted) { return }
    $btnRefresh.IsEnabled = $false
    $btnRefresh.Content = '刷新中…'
    $script:refreshRunspace = [System.Management.Automation.Runspaces.RunspaceFactory]::CreateRunspace()
    $script:refreshRunspace.Open()
    $script:refreshPS = [System.Management.Automation.PowerShell]::Create()
    $script:refreshPS.Runspace = $script:refreshRunspace
    [void]$script:refreshPS.AddScript({
        param($u)
        Invoke-RestMethod -Method Post -Uri "$u/api/refresh" -ContentType 'application/json' -Body '{}' -TimeoutSec 25 | Out-Null
    }).AddArgument($url)
    $script:refreshAsync = $script:refreshPS.BeginInvoke()
}

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Visible = $true
Set-TrayStatusIcon 'stale_unknown'

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$hudItem = $menu.Items.Add('打开 Mini HUD 悬浮卡')
$hudItem.Add_Click({ Show-Hud })
$openItem = $menu.Items.Add('打开独立配额台窗口')
$openItem.Add_Click({ Open-DashboardApp })
$refreshItem = $menu.Items.Add('立即刷新全部额度')
$refreshItem.Add_Click({ Start-AsyncRefresh })
[void]$menu.Items.Add('-')
$exitItem = $menu.Items.Add('退出 QuotaPilot 托盘')
$exitItem.Add_Click({
    $tray.Visible = $false
    $tray.Dispose()
    if ($script:currentIconHandle -ne [IntPtr]::Zero) {
        [void][QpNativeIcon]::DestroyIcon($script:currentIconHandle)
    }
    if ($serverProc -and -not $serverProc.HasExited) {
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
    $hud.Close()
    $mutex.ReleaseMutex()
    $mutex.Dispose()
    [System.Windows.Forms.Application]::Exit()
})
$tray.ContextMenuStrip = $menu

$tray.Add_MouseClick({
    param($s, $e)
    if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) {
        if ($hud.IsVisible) {
            $hud.Hide()
        } elseif (([DateTime]::UtcNow - $script:lastDeactivated).TotalMilliseconds -gt 220) {
            Show-Hud
        }
    }
})

$btnClose.Add_Click({ $hud.Hide() })
$btnOpen.Add_Click({ $hud.Hide(); Open-DashboardApp })
$btnRefresh.Add_Click({ Start-AsyncRefresh })
$hud.Add_Deactivated({
    $script:lastDeactivated = [DateTime]::UtcNow
    $hud.Hide()
})
$hud.Add_KeyDown({
    param($s, $e)
    if ($e.Key -eq [System.Windows.Input.Key]::Escape) { $hud.Hide() }
})

# Poll timer to keep tray color, tooltip, and HUD fresh + check async refresh completion.
$pollTimer = New-Object System.Windows.Forms.Timer
$pollTimer.Interval = 30000
$pollTimer.Add_Tick({ Update-HudAndTray })
$pollTimer.Start()

$asyncTimer = New-Object System.Windows.Forms.Timer
$asyncTimer.Interval = 300
$asyncTimer.Add_Tick({
    if ($script:refreshAsync -and $script:refreshAsync.IsCompleted) {
        $ok = $true
        try { [void]$script:refreshPS.EndInvoke($script:refreshAsync) } catch { $ok = $false }
        $script:refreshPS.Dispose()
        $script:refreshRunspace.Close()
        $script:refreshRunspace.Dispose()
        $script:refreshAsync = $null
        $btnRefresh.IsEnabled = $true
        $btnRefresh.Content = '刷新'
        Update-HudAndTray
        if ($ok) {
            $tray.ShowBalloonTip(1800, 'QuotaPilot', '已完成一轮实时额度刷新。', [System.Windows.Forms.ToolTipIcon]::Info)
        } else {
            $tray.ShowBalloonTip(2500, 'QuotaPilot', '刷新失败，请检查本地服务状态。', [System.Windows.Forms.ToolTipIcon]::Warning)
        }
    }
})
$asyncTimer.Start()

Update-HudAndTray
[System.Windows.Forms.Application]::Run()
