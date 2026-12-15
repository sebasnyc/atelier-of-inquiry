# One-shot local AI setup for Atelier (Ollama brain + semantic search). Run from the repo:
#   powershell -ExecutionPolicy Bypass -File scripts\setup_local_ai.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\setup_local_ai.ps1 -Model qwen3.5:9b   (reads images too; see docs\MODELS.md)
param(
    [Alias("Brain")][string]$Model = "qwen2.5:7b",
    [string]$Embed = "nomic-embed-text",
    [string]$Python = "python",
    [switch]$SkipLicenses,
    [switch]$SkipEval
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Run($exe, $argv) {
    Write-Host "`n>> $exe $($argv -join ' ')" -ForegroundColor Cyan
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "failed ($LASTEXITCODE): $exe $($argv -join ' ')" }
}

if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) { throw "Install Ollama first: https://ollama.com/download" }
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { nvidia-smi --query-gpu=name,memory.total --format=csv }
& ollama --version
if ($Model -like "qwen3.5*") {
    Write-Host "qwen3.5 needs a recent Ollama (older builds mis-parsed its tool calls). If tools misbehave, update Ollama." -ForegroundColor Yellow
}

Run ollama @("pull", $Model)
Run ollama @("pull", $Embed)
# Optional: local speech-to-text through Ollama (Settings > Ears > "Ollama (local, private)")
Write-Host "`nOptional: gemma4:e2b lets Ollama transcribe your voice on this PC. It's a download about the size of a small chat model (a few GB)." -ForegroundColor Yellow
$stt = Read-Host "Pull gemma4:e2b for local transcription? [y/N]"
if ($stt -match '^(y|yes)$') { Run ollama @("pull", "gemma4:e2b") } else { Write-Host "Skipped. Later: ollama pull gemma4:e2b" }
Run $Python @("-m", "pip", "install", "-r", "requirements.txt", "-r", "requirements-optional.txt")
if ($PSBoundParameters.ContainsKey("Model")) {
    # pin the chosen model so Atelier doesn't auto-pick another pulled one
    Run $Python @("-c", "import sys, atelier_brain as b; b.save_settings({'local_model': sys.argv[1]}); print('Atelier local model:', sys.argv[1])", $Model)
}
if (-not $SkipLicenses) { Run $Python @("scripts\fetch_licenses.py") }
if (-not $SkipEval) { Run $Python @("scripts\eval_retrieval.py") }
Run $Python @("scripts\embed_library.py", "--model", $Embed)
if (-not $SkipEval) { Run $Python @("scripts\eval_retrieval.py") }
Write-Host "`nDone. Start Atelier with: python app.py  (Win+Alt+A opens the orb)" -ForegroundColor Green
Write-Host "Models: qwen2.5:7b (default, fast, reliable tool calls) or qwen3.5:9b (stronger, reads images, ~6.6 GB). See docs\MODELS.md" -ForegroundColor Green
