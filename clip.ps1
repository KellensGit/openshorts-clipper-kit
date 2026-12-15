<#
.SYNOPSIS
  Clip a YouTube or Twitch link into captioned 9:16 shorts, one streamer per clip.

.EXAMPLE
  .\clip.ps1 "https://www.youtube.com/watch?v=VIDEO_ID"
  .\clip.ps1 "https://www.twitch.tv/videos/123456789" -Start 1:00:00 -End 1:20:00 -Clips 5
  .\clip.ps1 "https://www.twitch.tv/somechannel/clip/SomeClipSlug" -Min 10 -Max 45

  Finished clips land in %USERPROFILE%\openshorts\clips\<name>_final\.
  Safe to rerun: the same link reuses the finished OpenShorts job.
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Url,
    [int]$Clips = 0,
    [double]$Min = 12,
    [double]$Max = 60,
    [string]$Start = "",
    [string]$End = "",
    [string]$Name = "",
    [switch]$Cleanup,
    [switch]$NoSplit    # vlogs/podcasts: keep the model's moments whole, no streamer splitting
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$core = Join-Path $root "tools\clip_core.py"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Docker Desktop and the OpenShorts containers must be up.
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Docker isn't running. Start Docker Desktop, wait for 'Engine running', then try again."
    exit 1
}
# Ollama picks the moments. After sleep it can be running without answering,
# so check it and restart it if needed.
function Test-Ollama { try { Invoke-WebRequest http://127.0.0.1:11434/api/version -UseBasicParsing -TimeoutSec 5 | Out-Null; $true } catch { $false } }
if (-not (Test-Ollama)) {
    Write-Host "Ollama isn't answering; restarting it..."
    Get-Process | Where-Object { $_.Name -like "*ollama*" } | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep 2
    # Launch through Explorer, not from this shell: when Claude runs this script,
    # a direct child is closed whenever the Claude app updates or quits.
    # (The 16k context comes from the user variable OLLAMA_CONTEXT_LENGTH.)
    explorer.exe (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe")
    for ($i = 0; $i -lt 30 -and -not (Test-Ollama); $i++) { Start-Sleep 2 }
    if (-not (Test-Ollama)) { Write-Host "Ollama still isn't answering. Start Ollama from the Start menu and try again."; exit 1 }
}
Push-Location $root
try {
    $running = docker compose ps --services --filter status=running 2>$null
    if ($running -notcontains "backend") {
        Write-Host "Starting OpenShorts containers..."
        docker compose up -d | Out-Null
        for ($i = 0; $i -lt 60; $i++) {
            try { Invoke-WebRequest http://localhost:8000/docs -UseBasicParsing -TimeoutSec 5 | Out-Null; break } catch { Start-Sleep 5 }
        }
    }
    $pyArgs = @($Url, "--min", $Min, "--max", $Max)
    if ($Clips -gt 0) { $pyArgs += @("--clips", $Clips) }
    if ($Start) { $pyArgs += @("--start", $Start) }
    if ($End) { $pyArgs += @("--end", $End) }
    if ($Name) { $pyArgs += @("--name", $Name) }
    if ($Cleanup) { $pyArgs += "--cleanup" }
    if ($NoSplit) { $pyArgs += "--no-split" }
    # The pipeline runs inside the backend container, which has the API,
    # ffmpeg, OpenCV and the output folder. (Continue: Windows PowerShell
    # turns native stderr lines into errors, and Stop would abort on them.)
    $ErrorActionPreference = "Continue"
    Get-Content $core -Raw -Encoding UTF8 |
        docker compose exec -T -e PYTHONIOENCODING=utf-8 -e PYTHONUNBUFFERED=1 -w /app backend python - @pyArgs 2>&1 |
        Where-Object { $_ -notmatch "XNNPACK|absl::|inference_feedback|W0000" } |
        ForEach-Object { "$_" }
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
