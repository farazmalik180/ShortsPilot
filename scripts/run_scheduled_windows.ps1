param(
    [ValidateSet("dry_run", "private_upload", "live")]
    [string]$Mode = "live",
    [string]$Prompt = "",
    [switch]$Offline
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment python not found at $PythonExe. Run 'uv sync' first."
}

$LogDir = Join-Path $RepoRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Timestamp = Get-Date -Format "yyyy-MM-dd"
$LogFile = Join-Path $LogDir "scheduled-$Timestamp.log"

$env:MODE = $Mode
$env:TIMEZONE = "Asia/Karachi"
$env:PUBLISH_TIME = "19:00"
$env:YOUTUBE_IMMEDIATE_PUBLIC = "false"
$env:PYTHONIOENCODING = "utf-8"

# Ensure ffmpeg from imageio-ffmpeg is discoverable if system ffmpeg is not installed
$FfmpegDir = Join-Path $RepoRoot ".venv\Lib\site-packages\imageio_ffmpeg\binaries"
if (Test-Path $FfmpegDir) {
    $env:PATH = "$FfmpegDir;$env:PATH"
}

$ArgsList = @("-m", "flows.daily_pipeline")
if ($Offline) {
    $ArgsList += "--offline"
}
if ($Prompt) {
    $ArgsList += @("--prompt", $Prompt)
}

Add-Content -Path $LogFile -Value "=== [$(Get-Date -Format 'o')] Starting ShortsPilot (MODE=$Mode) ==="

$PrevErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $PythonExe @ArgsList *>> $LogFile
$ExitCode = $LASTEXITCODE
$ErrorActionPreference = $PrevErrorAction

Add-Content -Path $LogFile -Value "=== [$(Get-Date -Format 'o')] Pipeline exited with code $ExitCode ==="

# Best-effort sanitized telemetry sync to Hugging Face static dashboard (if HF_TOKEN set in env or .env)
if (-not $env:HF_TOKEN -and (Test-Path (Join-Path $RepoRoot ".env"))) {
    $HfLine = Get-Content (Join-Path $RepoRoot ".env") | Where-Object { $_ -match '^\s*HF_TOKEN\s*=' } | Select-Object -First 1
    if ($HfLine) {
        $TokenVal = ($HfLine -split '=', 2)[1].Trim().Trim('"').Trim("'")
        if ($TokenVal) { $env:HF_TOKEN = $TokenVal }
    }
}
if ($env:HF_TOKEN) {
    $ErrorActionPreference = "Continue"
    & $PythonExe -m dashboard.push_hf_space *>> $LogFile
    $ErrorActionPreference = $PrevErrorAction
}

exit $ExitCode
