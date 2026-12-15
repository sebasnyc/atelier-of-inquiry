# Chain: export -> embedder fine-tune -> LLM fine-tune. Run from anywhere:
#   powershell -ExecutionPolicy Bypass -File training\run_all.ps1 -Limit 2000
param(
    [ValidateSet("permissive", "personal")][string]$Licenses = "permissive",
    [int]$Limit = 0,
    [string]$Domains = "",
    [string]$Model = "qwen2.5:7b",
    [string]$Embed = "nomic",
    [string]$Base = "qwen3-4b",
    [string]$Python = "python",
    [switch]$IncludeVault,
    [switch]$IncludeChats,
    [switch]$SkipExport,
    [switch]$SkipEmbed,
    [switch]$SkipLLM,
    [switch]$Fresh
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Run($argv) {
    Write-Host "`n>> $Python $($argv -join ' ')" -ForegroundColor Cyan
    & $Python @argv
    if ($LASTEXITCODE -ne 0) { throw "step failed ($LASTEXITCODE): $($argv -join ' ')" }
}

Run @("training\hw.py")

if (-not $SkipExport) {
    $x = @("--licenses", $Licenses, "--model", $Model)
    if ($Limit) { $x += @("--limit", "$Limit") }
    if ($Domains) { $x += @("--domains", $Domains) }
    if ($IncludeVault) { $x += "--include-vault" }
    if ($Fresh) { $x += "--fresh" }
    if (-not $SkipEmbed) { Run (@("scripts\export_training.py", "--mode", "embed-pairs") + $x) }
    if (-not $SkipLLM) {
        $s = $x
        if ($IncludeChats) { $s += "--include-chats" }
        Run (@("scripts\export_training.py", "--mode", "sft") + $s)
    }
}

if (-not $SkipEmbed) { Run @("training\finetune_embedder.py", "--base", $Embed) }

if (-not $SkipLLM) {
    & $Python training\finetune_llm.py --base $Base
    if ($LASTEXITCODE -eq 3) { Write-Host "LLM fine-tune skipped: not enough GPU here (see above). The embedder and datasets are still done." -ForegroundColor Yellow }
    elseif ($LASTEXITCODE -ne 0) { throw "LLM fine-tune failed ($LASTEXITCODE)" }
}
Write-Host "`nDone. Outputs are in training\out\" -ForegroundColor Green
