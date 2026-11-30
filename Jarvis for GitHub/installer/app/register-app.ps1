# Makes Jarvis a "proper" installed Windows app (2026-11-29, "A: installed app"):
#   - a "Jarvis" entry in the Start menu (search "Jarvis" to find it, right-click > Pin to Start/taskbar)
#   - an entry in Settings > Apps > Installed apps, whose Uninstall button runs uninstall.ps1
#   register-app.ps1           -> add (or refresh) both
#   register-app.ps1 -Remove   -> take both away again (uninstall.ps1 does this too)
# Only the current Windows user is touched (no administrator rights needed).
# Keep this file ASCII-only (Windows PowerShell 5.1 reads it as ANSI).
param([switch] $Remove)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Programs = [Environment]::GetFolderPath('Programs')          # Start menu > All apps
$StartLink = Join-Path $Programs 'Jarvis.lnk'
$Key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\OpenJarvis'

if ($Remove) {
    Remove-Item $StartLink -Force -ErrorAction SilentlyContinue
    Remove-Item $Key -Recurse -Force -ErrorAction SilentlyContinue
    Write-Output 'Start menu entry and Installed apps entry removed.'
    exit 0
}

$icon = Join-Path $Root 'jarvis-round.ico'
$conhost = Join-Path $env:SystemRoot 'System32\conhost.exe'
$psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

# 1. Start menu shortcut (same as the Desktop one: starts Jarvis if needed, then opens his window).
$shell = New-Object -ComObject WScript.Shell
$l = $shell.CreateShortcut($StartLink)
$l.TargetPath = $conhost
$l.Arguments = "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Root\jarvis-control.ps1`" open"
$l.WorkingDirectory = $Root
$l.WindowStyle = 7
$l.IconLocation = "$icon,0"
$l.Description = 'Jarvis, your AI assistant'
$l.Save()

# 2. Settings > Apps > Installed apps entry.
$kb = 0
try {
    $sum = 0L
    foreach ($f in [IO.Directory]::EnumerateFiles($Root, '*', [IO.SearchOption]::AllDirectories)) {
        try { $sum += (New-Object IO.FileInfo $f).Length } catch { }
    }
    $kb = [int]([Math]::Min($sum / 1KB, [int]::MaxValue))
} catch { }
New-Item -Path $Key -Force | Out-Null
$values = [ordered]@{
    DisplayName          = 'Jarvis'
    DisplayIcon          = "$icon"
    DisplayVersion       = (Get-Date -Format 'yyyy.M.d')
    Publisher            = 'Jarvis (installed on this PC)'
    Comments             = 'Your AI assistant: chat, voice, PC tools and the command center.'
    InstallLocation      = $Root
    InstallDate          = (Get-Date -Format 'yyyyMMdd')
    UninstallString      = "`"$psExe`" -NoProfile -ExecutionPolicy Bypass -File `"$Root\uninstall.ps1`""
}
foreach ($k in $values.Keys) { New-ItemProperty -Path $Key -Name $k -Value $values[$k] -PropertyType String -Force | Out-Null }
foreach ($k in 'NoModify', 'NoRepair') { New-ItemProperty -Path $Key -Name $k -Value 1 -PropertyType DWord -Force | Out-Null }
if ($kb -gt 0) { New-ItemProperty -Path $Key -Name 'EstimatedSize' -Value $kb -PropertyType DWord -Force | Out-Null }

Write-Output "Start menu entry: $StartLink"
Write-Output "Installed apps entry: $Key (size $([Math]::Round($kb / 1MB, 1)) GB)"
