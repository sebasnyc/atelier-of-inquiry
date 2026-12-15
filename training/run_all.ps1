# Chain: export -> embedder fine-tune -> LLM fine-tune. Run from anywhere:
#   powershell -ExecutionPolicy Bypass -File training\run_all.ps1 -Limit 2000
#   desktop (RTX 4060 Ti 8 GB): -Base qwen2.5-7b      qwen3.5-9b needs a rented GPU: docs\CLOUD_TRAINING.md
# Every fine-tune writes training\runs\<name>-<time>\recipe.json (replay on a new base: python training\recipe.py replay)
param(
    [ValidateSet("permissive", "personal")][string]$Licenses = "permissive",
    [int]$Limit = 0,
    [string]$Domains = "",
    [string]$Model = "qwen2.5:7b",
    [string]$Embed = "nomic",
    [string]$Base = "qwen3-4b",
    [string]$Name = "atelier-tuned",
    [string]$EvalJson = "",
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
    $l = @("training\finetune_llm.py", "--base", $Base, "--name", $Name)
    if ($EvalJson) { $l += @("--eval-json", $EvalJson) }
    & $Python @l
    if ($LASTEXITCODE -eq 3) { Write-Host "LLM fine-tune skipped: not enough GPU here (see above). The embedder and datasets are still done." -ForegroundColor Yellow }
    elseif ($LASTEXITCODE -ne 0) { throw "LLM fine-tune failed ($LASTEXITCODE)" }
}
& $Python training\recipe.py list
Write-Host "`nDone. Outputs are in training\out\, recipes in training\runs\" -ForegroundColor Green
