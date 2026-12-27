# Starts the OpenJarvis web chat server (http://127.0.0.1:PORT, normally 8000) in the background.
# Run at logon by the Windows scheduled task "OpenJarvis"; also used by the
# "Jarvis" and "Restart Jarvis" shortcuts in Desktop\JARVIS.
# Keep this file ASCII-only (Windows PowerShell 5.1 reads it as ANSI).

$ErrorActionPreference = 'Stop'
$Root      = $PSScriptRoot    # the Jarvis folder (this script lives in it)
$KeyFile   = Join-Path $Root 'NVIDIA-API-KEY.txt'
$LogDir    = Join-Path $Root 'logs'
$StatusFile = Join-Path $LogDir 'status.txt'
# "jarvis serve" is run as `python -m openjarvis.cli serve`: the same program, but without the
# jarvis.exe launcher that uv writes for each PC (Smart App Control blocks such new .exe files).
$Jarvis    = Join-Path $Root 'src\.venv\Scripts\python.exe'
$Desktop   = [Environment]::GetFolderPath('Desktop')
# 2026-12-25: Windows runs a scheduled task, and all it starts, with LOW disk and memory priority. While a video was
# rendering Jarvis then stood still for minutes. This gives this script a normal share; what it starts inherits it.
try { & $Jarvis -I (Join-Path $Root 'src\src\openjarvis\server\fair_share.py') $PID 2>&1 | Out-Null } catch { }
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
$Port = Get-JarvisSetting 'PORT' '8000'
$Url  = "http://127.0.0.1:$Port"
# Only set for a test install made with the setup kit: its own Desktop folder and its
# own settings folder instead of <user>\.openjarvis.
$d = Get-JarvisSetting 'DESKTOP' ''; if ($d) { $Desktop = $d }
$h = Get-JarvisSetting 'JARVIS_HOME' ''; if ($h) { $env:OPENJARVIS_HOME = $h }

# Models shown in the web chat's model picker; the first is the chat's default. Tested
# 2026-11-04 with this account's free key: all answer and use tools correctly. (kimi-k2.6 and
# nemotron-3-super returned "Not found for account".) 2026-11-24: bolt-e4b added first - with
# Jarvis's real prompt it took ~1-3 s per step against ~20 s for super-vl on the free tier.
# 2026-12-25: nemotron-3-ultra-550b returned "Not found for account" too; Qwen 4 took its place.
$Models = @(
    'nvidia/nemotron-3.5-bolt-e4b',
    'nvidia/nemotron-3.5-super-vl-120b-a12b',
    'nvidia/nemotron-3.5-lightning-30b-a3b',
    'qwen/qwen4-35b-a3b'
)

New-Item -ItemType Directory -Force $LogDir | Out-Null

function Set-Status([string] $text) {
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    "$stamp  $text" | Out-File -FilePath $StatusFile -Encoding utf8
}

function Test-JarvisUp {
    try {
        $r = Invoke-WebRequest -Uri "$Url/health" -UseBasicParsing -TimeoutSec 3
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

if (Test-JarvisUp) { Set-Status 'Jarvis is already running.'; exit 0 }

# --- NVIDIA key (pasted by the user into NVIDIA-API-KEY.txt) -----------------
$key = ''
if (Test-Path $KeyFile) { $keyRaw = Get-Content -LiteralPath $KeyFile -Raw; if ($keyRaw) { $key = "$keyRaw" } }
$key = $key.Trim().Trim('"', "'").Trim()
$key = $key -replace '^(NIM_API_KEY|NVIDIA_API_KEY)\s*=\s*', ''
$key = $key.Trim().Trim('"', "'").Trim()
if (-not $key.StartsWith('nvapi-')) {
    Set-Status "NOT STARTED: no NVIDIA key found. Paste your key (it starts with nvapi-) into $KeyFile, save it, then use the 'Restart Jarvis' shortcut."
    exit 2
}

# --- Telegram bot token (optional; pasted by the user into TELEGRAM-BOT-TOKEN.txt).
# Telegram itself is switched on in config.toml [channel] only for the user's own
# chat id, so nobody else can talk to this Jarvis through the bot.
# (An empty file must not stop Jarvis: Get-Content -Raw returns $null for it.)
$TgFile = Join-Path $Root 'TELEGRAM-BOT-TOKEN.txt'
try {
    $tgRaw = $null
    if (Test-Path $TgFile) { $tgRaw = Get-Content -LiteralPath $TgFile -Raw }
    if ($tgRaw) {
        $tg = "$tgRaw".Trim().Trim('"', "'").Trim()
        if ($tg -match '^\d{5,}:[A-Za-z0-9_-]{30,}$') { $env:TELEGRAM_BOT_TOKEN = $tg }
    }
} catch { }

# --- Start the offline model early (2026-11-12) -----------------------------------
# Ollama takes a while to come up on the first start after the PC is switched on; launching
# it now lets that overlap the package check below (Start-Ollama later only waits for it).
$Ollama = Join-Path $Root 'tools\ollama\ollama.exe'
$env:OLLAMA_HOST = 'http://127.0.0.1:11434'   # only this PC can reach it
$env:OLLAMA_MODELS = Join-Path $Root 'models'
$env:OLLAMA_FLASH_ATTENTION = '1'
$env:OLLAMA_KV_CACHE_TYPE = 'q8_0'             # smaller working memory on the 4 GB GPU
$env:OLLAMA_KEEP_ALIVE = '30m'                 # free the GPU after 30 idle minutes
$env:OLLAMA_CONTEXT_LENGTH = '32768'
$EarlyOllama = $false
if ((Test-Path $Ollama) -and -not (Get-Process -Name ollama -ErrorAction SilentlyContinue)) {
    New-Item -ItemType Directory -Force $LogDir | Out-Null
    Start-Process -FilePath $Ollama -ArgumentList 'serve' -WorkingDirectory $Root -NoNewWindow `
        -RedirectStandardOutput (Join-Path $LogDir 'ollama.log') `
        -RedirectStandardError (Join-Path $LogDir 'ollama.err.log') | Out-Null
    $EarlyOllama = $true
}

# --- Put back packages a Jarvis update removed (voice, PDF, GPU PyTorch) -------
Set-Status 'Checking Jarvis packages (a repair after an update can take a few minutes)...'
& (Join-Path $Root 'ensure-packages.ps1')

# --- Environment for the server ------------------------------------------------
$env:NIM_API_KEY = $key
$env:NIM_MODELS = ($Models -join ',')
$env:OPENJARVIS_TASK_RESULTS_DIR = Join-Path $Desktop 'JARVIS\Scheduled task results'
$env:PYTHONUTF8 = '1'             # non-English file names work with the Desktop tools
$env:PYTHONIOENCODING = 'utf-8'
# 2026-11-28 ("improve the speed"): numpy/scipy's maths library reserved ~350 MB of buffers
# (one per core) in each Jarvis program; one thread is plenty for what Jarvis does with it, and
# the memory goes to loading the speech model instead. CT2_USE_MKL=0: the speech library's CPU
# maths without Intel MKL's ~700 MB of buffers (Jarvis's own listening runs on the GPU).
$env:OPENBLAS_NUM_THREADS = '1'
$env:CT2_USE_MKL = '0'
$env:PYTHONUNBUFFERED = '1'       # write the log as it happens
$env:NO_COLOR = '1'
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
$env:OPENJARVIS_INCLUDE_DATETIME = '1'   # tell the AI today's date and time
# Jarvis-style "AI polish" on the voice (2026-11-10); VOICE_POLISH=off in JARVIS-SETTINGS.txt turns it off.
$env:OPENJARVIS_TTS_POLISH = Get-JarvisSetting 'VOICE_POLISH' 'on'
# How loud the voice is (2026-11-25): normal = Kokoro as made (quiet), loud = ~+9 dB, louder = ~+12 dB.
$env:OPENJARVIS_TTS_VOLUME = Get-JarvisSetting 'VOICE_VOLUME' 'loud'
# Jarvis Lite on the phone (2026-12-02) borrows the PC's voice through Tailscale: allow exactly its
# web address (jarvis-lite\URL.txt) as a browser origin, next to the usual development ones.
$liteUrl = Join-Path $Root 'jarvis-lite\URL.txt'
if (Test-Path $liteUrl) {
    $env:OPENJARVIS_CORS_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173,' + (Get-Content $liteUrl -Raw).Trim()
}
# Load the speaking voice at start (on) or the first time Jarvis speaks (off, saves ~2.7 GB).
$VoicePreload = (Get-JarvisSetting 'VOICE_PRELOAD' 'off') -in @('on', '1', 'yes', 'true')
$env:OPENJARVIS_VOICE_PRELOAD = $(if ($VoicePreload) { 'on' } else { 'off' })
# Words that help the speech recogniser spell things right (2026-11-22): "Hey Jarvis", the city,
# and VOICE_WORDS from JARVIS-SETTINGS.txt. Names can bias it (a hint "Amma" turned "Mom" into
# "Amma" in a test), so only add words that are often misheard.
$hintCity = Get-JarvisSetting 'CITY' ''
$env:OPENJARVIS_STT_HINTS = ('Hey Jarvis. ' + $(if ($hintCity) { "Weather in $hintCity. " } else { '' }) +
    (Get-JarvisSetting 'VOICE_WORDS' 'Open WhatsApp, Spotify, YouTube.')).Trim()

# One second of silence as a 16 kHz WAV (warms up listening when there's no recording yet).
function New-SilentWav([string] $path) {
    $rate = 16000; $bytes = $rate * 2
    $bw = New-Object IO.BinaryWriter([IO.File]::Create($path))
    try {
        $bw.Write([Text.Encoding]::ASCII.GetBytes('RIFF')); $bw.Write([int](36 + $bytes))
        $bw.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt ')); $bw.Write([int]16); $bw.Write([int16]1)
        $bw.Write([int16]1); $bw.Write([int]$rate); $bw.Write([int]($rate * 2)); $bw.Write([int16]2); $bw.Write([int16]16)
        $bw.Write([Text.Encoding]::ASCII.GetBytes('data')); $bw.Write([int]$bytes); $bw.Write((New-Object byte[] $bytes))
    } finally { $bw.Close() }
}
# GPU listening: faster-whisper (CTranslate2) needs NVIDIA cuBLAS 12, installed
# as the nvidia-cublas-cu12 package (ensure-packages.ps1 keeps it there).
$env:Path = (Join-Path $Root 'src\.venv\Lib\site-packages\nvidia\cublas\bin') + ';' + $env:Path

# Windows time zone -> IANA name, so "every day at 8 AM" means 8 AM here.
$tzMap = @{
    'India Standard Time' = 'Asia/Kolkata'; 'Sri Lanka Standard Time' = 'Asia/Colombo'
    'Nepal Standard Time' = 'Asia/Kathmandu'; 'Bangladesh Standard Time' = 'Asia/Dhaka'
    'Arabian Standard Time' = 'Asia/Dubai'; 'Singapore Standard Time' = 'Asia/Singapore'
    'China Standard Time' = 'Asia/Shanghai'; 'Tokyo Standard Time' = 'Asia/Tokyo'
    'GMT Standard Time' = 'Europe/London'; 'W. Europe Standard Time' = 'Europe/Berlin'
    'Central European Standard Time' = 'Europe/Warsaw'; 'Romance Standard Time' = 'Europe/Paris'
    'Eastern Standard Time' = 'America/New_York'; 'Central Standard Time' = 'America/Chicago'
    'Mountain Standard Time' = 'America/Denver'; 'Pacific Standard Time' = 'America/Los_Angeles'
    'AUS Eastern Standard Time' = 'Australia/Sydney'; 'UTC' = 'UTC'
}
$winTz = (Get-TimeZone).Id
if ($tzMap.ContainsKey($winTz)) { $env:OPENJARVIS_TIMEZONE = $tzMap[$winTz] }

# --- Local offline model (Ollama, in tools\ollama; models in .\models) ---------
$Ollama = Join-Path $Root 'tools\ollama\ollama.exe'
$env:OLLAMA_HOST = 'http://127.0.0.1:11434'   # only this PC can reach it
$env:OLLAMA_MODELS = Join-Path $Root 'models'
$env:OLLAMA_FLASH_ATTENTION = '1'
$env:OLLAMA_KV_CACHE_TYPE = 'q8_0'             # smaller working memory on the 4 GB GPU
$env:OLLAMA_KEEP_ALIVE = '30m'                 # free the GPU after 30 idle minutes
$env:OLLAMA_CONTEXT_LENGTH = '32768'
$env:JARVIS_NUM_CTX = '32768'                  # Jarvis prompts with tools reach ~24k tokens

function Test-OllamaUp {
    try {
        $r = Invoke-WebRequest -Uri 'http://127.0.0.1:11434/api/version' -UseBasicParsing -TimeoutSec 2
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

function Start-Ollama {
    if (-not (Test-Path $Ollama) -or (Test-OllamaUp)) { return }
    # (Usually it was already launched early, above, and only needs waiting for.)
    if (-not (Get-Process -Name ollama -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $Ollama -ArgumentList 'serve' -WorkingDirectory $Root -NoNewWindow `
            -RedirectStandardOutput (Join-Path $LogDir 'ollama.log') `
            -RedirectStandardError (Join-Path $LogDir 'ollama.err.log') | Out-Null
    }
    # Jarvis only lists local models if Ollama answers when Jarvis starts.
    for ($i = 0; $i -lt 30 -and -not (Test-OllamaUp); $i++) { Start-Sleep -Seconds 1 }
}

function Start-VoicePopup {
    # "Hey Jarvis" pop-up (own Python environment in voice-popup\; it exits at
    # once if it is already running). Started early so that while the server is
    # still loading it can at least say so.
    $popupPy = Join-Path $Root 'voice-popup\.venv\Scripts\pythonw.exe'
    if (Test-Path $popupPy) {
        Start-Process -FilePath $popupPy -WorkingDirectory (Join-Path $Root 'voice-popup') `
            -ArgumentList @('-I', "`"$(Join-Path $Root 'voice-popup\jarvis_voice.py')`"")
    }
}
Start-VoicePopup

# Jarvis's icon next to the clock (2026-11-29, "A: installed app"): click to open him, right-click
# for Command center / Restart / Stop. It exits at once if it is already running. "Hide this icon"
# in its menu writes logs\tray-hidden.txt; that lasts until Jarvis next starts.
$TrayHidden = Join-Path $LogDir 'tray-hidden.txt'
Remove-Item -Force $TrayHidden -ErrorAction SilentlyContinue
function Start-TrayIcon {
    $trayPy = Join-Path $Root 'voice-popup\.venv\Scripts\pythonw.exe'
    $trayScript = Join-Path $Root 'tray\jarvis_tray.py'
    if ((Test-Path $trayPy) -and (Test-Path $trayScript) -and -not (Test-Path $TrayHidden)) {
        Start-Process -FilePath $trayPy -WorkingDirectory (Join-Path $Root 'tray') `
            -ArgumentList @('-I', "`"$trayScript`"")
    }
}
function Test-TrayIconRunning {
    try {
        $hit = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction Stop |
            Where-Object { $_.CommandLine -match 'jarvis_tray\.py' } | Select-Object -First 1
        return [bool]$hit
    } catch { return $true }
}
Start-TrayIcon

# --- Self-heal (2026-11-28, "can u add self heal to fix himself") ---------------------------------
# While Jarvis runs, this script keeps an eye on him (see the loop below) and fixes what it can.
# Every fix is written to logs\self-heal.log; "Jarvis, check yourself" reads it.
$HealLog = Join-Path $LogDir 'self-heal.log'
function Write-HealLog([string] $text) {
    try {
        if ((Test-Path $HealLog) -and (Get-Item $HealLog).Length -gt 200KB) {
            Move-Item -Force $HealLog (Join-Path $LogDir 'self-heal.previous.log')
        }
        "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $text" | Out-File -FilePath $HealLog -Append -Encoding utf8
    } catch { }
}
function Test-JarvisAnswers {
    try {
        $r = Invoke-WebRequest -Uri "$Url/health" -UseBasicParsing -TimeoutSec 10
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}
function Test-VoicePopupRunning {
    try {
        $hit = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction Stop |
            Where-Object { $_.CommandLine -match 'jarvis_voice\.py' } | Select-Object -First 1
        return [bool]$hit
    } catch { return $true }   # can't tell: leave it alone
}
function Stop-JarvisServer($proc, [string] $why) {
    Write-HealLog $why
    Set-Status "$why Starting Jarvis again..."
    # 2026-12-14: was "taskkill /T". Windows reuses process numbers, so taskkill /T also ended
    # unrelated older programs whose (long gone) parent had the same number - it killed the
    # self-upgrade guard and this script. Now only programs started after the server are ended.
    try { Stop-JarvisTree $proc.Id $proc.StartTime } catch { }
    try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
    try { $proc.WaitForExit(15000) | Out-Null } catch { }
}

function Stop-JarvisTree([int] $parentId, [datetime] $since) {
    $kids = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$parentId" -ErrorAction SilentlyContinue |
        Where-Object { $_.CreationDate -ge $since.AddSeconds(-1) })
    foreach ($k in $kids) {
        Stop-JarvisTree ([int]$k.ProcessId) $k.CreationDate
        try { Stop-Process -Id $k.ProcessId -Force -ErrorAction SilentlyContinue } catch { }
    }
}

# 2026-12-25: when Jarvis hung and was restarted, a helper left over from the old server could still hold the log file.
# That error ended this script, so Jarvis stayed off. Now it waits for the file, or writes to another one this time.
function Move-OldLog([string] $path) {
    for ($i = 0; $i -lt 15 -and (Test-Path $path); $i++) {
        try { Move-Item -Force -ErrorAction Stop $path ($path -replace '\.((err\.)?log)$', '.previous.$1') } catch { Start-Sleep -Seconds 2 }
    }
    if (Test-Path $path) { return ($path -replace '\.((err\.)?log)$', ".$(Get-Date -Format 'HHmmss').`$1") }
    return $path
}

# --- Run the server; restart it if it crashes (max 5 quick crashes) -----------
$crashes = @()
while ($true) {
    Start-Ollama
    $log = Move-OldLog (Join-Path $LogDir 'jarvis-server.log')
    # 2026-11-29: keep the last run's error log too (it explains why a restart was needed).
    $errLog = Move-OldLog (Join-Path $LogDir 'jarvis-server.err.log')
    Set-Status 'Starting Jarvis...'
    $started = Get-Date
    try {
        $p = Start-Process -FilePath $Jarvis -ArgumentList @('-P', '-m', 'openjarvis.cli', 'serve') -WorkingDirectory $Root `
            -RedirectStandardOutput $log -RedirectStandardError $errLog -NoNewWindow -PassThru
    } catch {                                              # e.g. the PC is out of memory for a moment
        Write-HealLog "Jarvis couldn't be started ($($_.Exception.Message)); trying again in 30 seconds."
        Set-Status 'Jarvis could not start; trying again in 30 seconds...'
        Start-Sleep -Seconds 30
        continue
    }
    $null = $p.Handle   # keeps the handle so ExitCode is available later
    $p.Id | Out-File -FilePath (Join-Path $LogDir 'jarvis-server.pid') -Encoding ascii
    $up = $false
    # Local change (2026-11-27): wait up to 15 minutes. If the server is still not answering by
    # then, it is stuck (this happened when the PC was short of memory), so end it; the loop below
    # starts a fresh one. (The server's own watchdog normally does this after 10 minutes and notes
    # why in logs\startup-stuck.txt; this catches the case where it is too frozen to.)
    while (-not $p.HasExited -and ((Get-Date) - $started).TotalMinutes -lt 15) {
        if (Test-JarvisUp) { $up = $true; Set-Status "Jarvis is running at $Url"; break }
        Start-Sleep -Seconds 1
    }
    if (-not $up -and -not $p.HasExited) {
        Set-Status 'Jarvis got stuck while starting; starting it again...'
        & "$env:SystemRoot\System32\taskkill.exe" /F /T /PID $p.Id 2>&1 | Out-Null
        $p.WaitForExit(15000) | Out-Null
    }
    # Warm up the voice. Listening (Whisper) is loaded now, so "Hey Jarvis" reacts quickly.
    # Speaking (Kokoro: about 2.7 GB with its graphics-card libraries) loads the first time
    # Jarvis speaks instead, to keep memory free (2026-11-12, the user's choice: the PC was
    # running out of memory). VOICE_PRELOAD=on in JARVIS-SETTINGS.txt loads it now, as before.
    if ($up) {
        try {
            $warm = Join-Path $LogDir 'voice-warmup.wav'
            if ($VoicePreload) {
                Invoke-WebRequest -Uri "$Url/v1/speech/synthesize" -Method Post `
                    -ContentType 'application/json' -Body '{"text": "Jarvis is ready."}' `
                    -OutFile $warm -UseBasicParsing -TimeoutSec 300
            } elseif (-not (Test-Path $warm)) {
                New-SilentWav $warm
            }
            # 2026-11-28: in the background, so the self-heal watch below starts at once (listening
            # loads in the background since 2026-11-27 and can take minutes when memory is low).
            Start-Process -FilePath "$env:SystemRoot\System32\curl.exe" -WindowStyle Hidden -ArgumentList @(
                '-s', '-m', '900', '-o', 'NUL', '-F', "`"file=@$warm;type=audio/wav`"", '-F', 'warmup=1',
                "$Url/v1/speech/transcribe") | Out-Null
        } catch { }
        Start-VoicePopup   # in case it had stopped
    }
    # Self-heal watch (2026-11-28): every 30 seconds, while the server runs.
    #  - Jarvis asked to be restarted ("restart yourself", or a self-check that found listening
    #    broken): restart once the answer has had ~20 s to be spoken.
    #  - The server stopped answering for about 2.5 minutes (4 checks in a row): restart it.
    #  - The voice bar closed: start it again (checked every minute).
    $misses = 0; $tick = 0
    $restartFile = Join-Path $LogDir 'restart-request.txt'
    if (Test-Path $restartFile) { Remove-Item -Force $restartFile -ErrorAction SilentlyContinue }
    while (-not $p.WaitForExit(30000)) {
        $tick++
        if ((Test-Path $restartFile) -and ((Get-Date) - (Get-Item $restartFile).LastWriteTime).TotalSeconds -ge 20) {
            $why = (Get-Content $restartFile -Raw -ErrorAction SilentlyContinue)
            Remove-Item -Force $restartFile -ErrorAction SilentlyContinue
            Stop-JarvisServer $p ("Restarting as asked (" + ($why -replace '^\S+ \S+\s+', '').Trim() + ").")
            $crashes = @()   # not a crash
            break
        }
        if (Test-JarvisAnswers) { $misses = 0 } else {
            $misses++
            if ($misses -ge 4) { Stop-JarvisServer $p 'Jarvis had stopped answering for about 2.5 minutes.'; break }
        }
        if ($up -and ($tick % 2) -eq 0 -and -not (Test-VoicePopupRunning)) {
            Write-HealLog 'The voice bar had closed; started it again.'
            Start-VoicePopup
        }
        if (($tick % 2) -eq 1 -and -not (Test-Path $TrayHidden) -and -not (Test-TrayIconRunning)) {
            Write-HealLog 'The tray icon had closed; started it again.'
            Start-TrayIcon
        }
    }
    $code = $p.ExitCode
    if (((Get-Date) - $started).TotalMinutes -gt 10) { $crashes = @() }
    $crashes += $started
    if ($crashes.Count -ge 5) {
        Set-Status "STOPPED: Jarvis crashed 5 times in a row (last exit code $code). See $LogDir\jarvis-server.err.log"
        exit 1
    }
    Set-Status "Jarvis stopped (exit code $code); restarting in 10 seconds..."
    Start-Sleep -Seconds 10
}
