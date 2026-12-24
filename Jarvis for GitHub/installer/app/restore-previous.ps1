# Puts the previous Jarvis back if an update went wrong (2026-12-24).
#   restore-previous.ps1 save      -> keep a copy of the version that is installed now (the installer does this)
#   restore-previous.ps1 restore   -> put that copy back
# Never touched: keys, settings, chats, memories (data), pictures and logs.
# Keep this file ASCII-only (Windows PowerShell 5.1 reads it as ANSI).
param(
    [ValidateSet('save', 'restore')] [string] $Action = 'restore',
    [string] $Root = $PSScriptRoot,
    [string] $JarvisHome = (Join-Path $env:USERPROFILE '.openjarvis'),
    [switch] $NoStart,           # inside the installer: don't stop or start Jarvis
    [switch] $FilesOnly          # testing: also don't get packages
)
$ErrorActionPreference = 'Stop'
$Keep = Join-Path $Root 'previous-version'
$Done = Join-Path $Keep 'complete.txt'          # written last: without it the copy is not used
$Folders = 'pc-tools', 'image-tools', 'google-tools', 'voice-popup', 'code-runner', 'tray'
$SkipDirs = '.venv', 'node_modules', '__pycache__', '.git', 'inbox'

function Copy-Tree([string] $from, [string] $to, [switch] $Mirror) {
    $mode = if ($Mirror) { '/MIR' } else { '/E' }
    & robocopy.exe $from $to $mode /XD $SkipDirs /R:2 /W:2 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copying $from failed (robocopy $LASTEXITCODE)" }
    $global:LASTEXITCODE = 0
}

if ($Action -eq 'save') {
    if (-not (Test-Path -LiteralPath (Join-Path $Root 'src\pyproject.toml'))) { 'Nothing installed yet.'; exit 0 }
    $new = "$Keep.new"
    if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
    New-Item -ItemType Directory -Force $new | Out-Null
    Copy-Tree (Join-Path $Root 'src') (Join-Path $new 'src')
    foreach ($d in $Folders) {
        if (Test-Path -LiteralPath (Join-Path $Root $d)) { Copy-Tree (Join-Path $Root $d) (Join-Path $new "app\$d") }
    }
    New-Item -ItemType Directory -Force (Join-Path $new 'app') | Out-Null
    Get-ChildItem -LiteralPath $Root -Filter *.ps1 -File | Copy-Item -Destination (Join-Path $new 'app')
    foreach ($f in 'version.txt') {
        if (Test-Path -LiteralPath (Join-Path $Root $f)) { Copy-Item -LiteralPath (Join-Path $Root $f) -Destination (Join-Path $new 'app') }
    }
    $config = Join-Path $JarvisHome 'config.toml'
    if (Test-Path -LiteralPath $config) { Copy-Item -LiteralPath $config -Destination (Join-Path $new 'config.toml') }
    Get-Date -Format 'yyyy-MM-dd HH:mm' | Out-File (Join-Path $new 'complete.txt') -Encoding ascii
    if (Test-Path -LiteralPath $Keep) { Remove-Item -LiteralPath $Keep -Recurse -Force }
    Move-Item -LiteralPath $new -Destination $Keep
    'Saved a copy of the installed version.'
    exit 0
}

if (-not (Test-Path -LiteralPath $Done)) { 'There is no complete copy of a previous version to put back.'; exit 2 }
if (-not $FilesOnly -and -not $NoStart) { & (Join-Path $Root 'jarvis-control.ps1') stop }
$lock = Join-Path $Root 'src\uv.lock'
$before = if (Test-Path -LiteralPath $lock) { (Get-FileHash -LiteralPath $lock).Hash } else { '' }
Copy-Tree (Join-Path $Keep 'src') (Join-Path $Root 'src') -Mirror
Copy-Tree (Join-Path $Keep 'app') $Root
if (-not (Test-Path -LiteralPath (Join-Path $Keep 'app\version.txt'))) {
    Remove-Item -LiteralPath (Join-Path $Root 'version.txt') -Force -ErrorAction SilentlyContinue
}
if (Test-Path -LiteralPath (Join-Path $Keep 'config.toml')) {
    Copy-Item -LiteralPath (Join-Path $Keep 'config.toml') -Destination (Join-Path $JarvisHome 'config.toml') -Force
}
Remove-Item -LiteralPath (Join-Path $Root 'update-in-progress.txt') -Force -ErrorAction SilentlyContinue
'The previous version of Jarvis is back.'
if (-not $FilesOnly) {
    $uv = Get-ChildItem -LiteralPath (Join-Path $Root 'tools') -Recurse -Filter uv.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    # The same places the installer uses, so nothing is downloaded twice
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Root 'python'
    $env:UV_CACHE_DIR = Join-Path $Root 'cache\uv'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    if ($uv -and (Test-Path -LiteralPath $lock) -and (Get-FileHash -LiteralPath $lock).Hash -ne $before) {
        'Getting its matching packages (this can take a few minutes)...'
        Push-Location (Join-Path $Root 'src')
        $ErrorActionPreference = 'Continue'
        & $uv.FullName sync --frozen --inexact --python (Join-Path $Root 'src\.venv\Scripts\python.exe') --extra desktop --extra pdf --extra voice
        if ($LASTEXITCODE -ne 0) { 'Some packages could not be fetched. Check the internet and run this once more.' }
        Pop-Location
    }
    if (-not $NoStart) { & (Join-Path $Root 'jarvis-control.ps1') open }
}
exit 0
