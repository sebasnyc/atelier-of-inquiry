# One-shot local AI setup for Atelier (Ollama brain + semantic search). Run from the repo:
#   powershell -ExecutionPolicy Bypass -File scripts\setup_local_ai.ps1
param(
    [string]$Brain = "qwen2.5:7b",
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

Run ollama @("pull", $Brain)
Run ollama @("pull", $Embed)
Run $Python @("-m", "pip", "install", "-r", "requirements.txt", "-r", "requirements-optional.txt")
if (-not $SkipLicenses) { Run $Python @("scripts\fetch_licenses.py") }
if (-not $SkipEval) { Run $Python @("scripts\eval_retrieval.py") }
Run $Python @("scripts\embed_library.py", "--model", $Embed)
if (-not $SkipEval) { Run $Python @("scripts\eval_retrieval.py") }
Write-Host "`nDone. Start Atelier with: python app.py  (Win+Alt+A opens the orb)" -ForegroundColor Green
