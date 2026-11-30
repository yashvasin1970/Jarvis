# Helper behind the Desktop\JARVIS shortcuts.
#   jarvis-control.ps1 open     -> start Jarvis if needed, then open the web chat
#   jarvis-control.ps1 restart  -> stop Jarvis, start it again, open the web chat
#   jarvis-control.ps1 stop     -> stop Jarvis
# Keep this file ASCII-only (Windows PowerShell 5.1 reads it as ANSI).
param([ValidateSet('open', 'restart', 'stop')] [string] $Action = 'open')

$Root = $PSScriptRoot    # the Jarvis folder (this script lives in it)
# Values from JARVIS-SETTINGS.txt next to this script (lines like PORT=8000; # = comment).
function Get-JarvisSetting([string] $name, [string] $default = '') {
    $f = Join-Path $Root 'JARVIS-SETTINGS.txt'
    if (Test-Path -LiteralPath $f) {
        foreach ($line in [IO.File]::ReadAllLines($f)) {
            $k, $v = $line -split '=', 2
            if ($null -ne $v -and -not $k.Trim().StartsWith('#') -and $k.Trim() -eq $name) {
                if ($v.Trim()) { return $v.Trim() }
            }
        }
    }
    return $default
}
$Url = "http://127.0.0.1:$(Get-JarvisSetting 'PORT' '8000')"
$TaskName = 'OpenJarvis'
$StatusFile = Join-Path $Root 'logs\status.txt'

function Test-JarvisUp {
    try {
        $r = Invoke-WebRequest -Uri "$Url/health" -UseBasicParsing -TimeoutSec 3
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

function Show-Message([string] $text) {
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show($text, 'Jarvis', 'OK', 'Information')
}

function Stop-Jarvis {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $venv = Join-Path $Root 'src\.venv\'
    $node = Join-Path $Root 'tools\node\'
    $ollama = Join-Path $Root 'tools\ollama\'
    $popup = Join-Path $Root 'voice-popup\'
    $python = Join-Path $Root 'python\'      # base interpreter: voice pop-up, open-things add-on
    $imgTools = Join-Path $Root 'image-tools\'
    $gTools = Join-Path $Root 'google-tools\'
    # 2026-11-22: Windows sometimes hides a process's file path (ExecutablePath is empty), so
    # Jarvis's Python processes are also matched by their command line, and the sweep is
    # repeated: on 2026-11-15 a single pass left the voice bar and the server running.
    $prefixes = @($venv, $node, $ollama, $popup, $imgTools, $gTools, $python)
    $rootLike = '*' + $Root.TrimEnd('\') + '\*'
    for ($pass = 0; $pass -lt 3; $pass++) {
        $procs = @(Get-CimInstance Win32_Process | Where-Object {
            $exe = $_.ExecutablePath
            # the tray icon stays (2026-11-29), so Jarvis can be started again from it
            $_.ProcessId -ne $PID -and $_.CommandLine -notmatch 'jarvis_tray\.py' -and (
                ($exe -and @($prefixes | Where-Object { $exe.StartsWith($_, 'OrdinalIgnoreCase') }).Count -gt 0) -or
                ($_.Name -in 'python.exe', 'pythonw.exe', 'node.exe' -and $_.CommandLine -like $rootLike) -or
                ($_.Name -eq 'powershell.exe' -and $_.CommandLine -like '*-File*start-jarvis.ps1*'))
        })
        if ($procs.Count -eq 0) { break }
        $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 2
    }
    for ($i = 0; $i -lt 20 -and (Test-JarvisUp); $i++) { Start-Sleep -Milliseconds 500 }
}

# A small Windows notification (tray balloon) while Jarvis is still starting.
$script:Tray = $null
function Show-Starting {
    if ($script:Tray) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        $t = New-Object System.Windows.Forms.NotifyIcon
        $ico = Join-Path $Root 'jarvis-round.ico'
        $t.Icon = if (Test-Path $ico) { New-Object System.Drawing.Icon $ico } else { [System.Drawing.SystemIcons]::Information }
        $t.Text = 'Jarvis is starting...'
        $t.Visible = $true
        $t.ShowBalloonTip(8000, 'Jarvis is starting up',
            'This can take a few minutes after you switch on the PC. His window will open by itself when he is ready.',
            [System.Windows.Forms.ToolTipIcon]::Info)
        $script:Tray = $t
    } catch { }
}
function Hide-Starting {
    if ($script:Tray) { $script:Tray.Visible = $false; $script:Tray.Dispose(); $script:Tray = $null }
}

function Start-Jarvis {
    if (Test-JarvisUp) { return $true }
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        Start-ScheduledTask -TaskName $TaskName
    } else {
        Start-Process -FilePath 'conhost.exe' -ArgumentList @('--headless', 'powershell.exe',
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$Root\start-jarvis.ps1`"")
    }
    # Startup usually takes 1-2 minutes, but the first start after switching the PC on can
    # take 10-15 (2026-11-12: nothing is cached yet and antivirus checks every file). Keep
    # waiting - with a notification - while the launcher says it is still starting; stop
    # early only if it gave up.
    try {
        for ($i = 0; $i -lt 900; $i++) {
            Start-Sleep -Seconds 1
            if (Test-JarvisUp) { return $true }
            if ($i -eq 8) { Show-Starting }
            if ($i -gt 5 -and (Test-Path $StatusFile)) {
                $s = Get-Content $StatusFile -Raw
                if ($s -match 'NOT STARTED|STOPPED:') { return $false }
            }
        }
        return (Test-JarvisUp)
    } finally {
        Hide-Starting
    }
}

# Opens Jarvis in its own app window (Edge app mode: no tabs or address bar),
# or in the default browser if Edge is missing.
function Open-JarvisWindow {
    $edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
              "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($edge) { Start-Process -FilePath $edge -ArgumentList "--app=$Url/" }
    else { Start-Process $Url }
}

if ($Action -eq 'stop') {
    Stop-Jarvis
    # the tray icon reads this to say "Jarvis is stopped - click to start him"
    try { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  Stopped by you." | Out-File -FilePath $StatusFile -Encoding utf8 } catch { }
    Show-Message 'Jarvis has been stopped. Use the "Jarvis" shortcut to start it again.'; exit 0 }
if ($Action -eq 'restart') { Stop-Jarvis }

if (Start-Jarvis) {
    Open-JarvisWindow
} else {
    $why = if (Test-Path $StatusFile) { (Get-Content $StatusFile -Raw).Trim() } else { 'No status recorded.' }
    Show-Message "Jarvis could not start.`r`n`r`n$why`r`n`r`nLogs: $Root\logs"
}
