# Switch this checkout to the stable channel (origin/stable, moved only on releases), or back to main.
#   powershell -ExecutionPolicy Bypass -File scripts\use_stable_channel.ps1          # follow releases
#   powershell -ExecutionPolicy Bypass -File scripts\use_stable_channel.ps1 -Back    # follow main again
# The updater pulls whatever branch is checked out, so this decides what reaches this machine.
param(
    [switch]$Back,
    [switch]$Force,
    [string]$Remote = "origin"
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function G {
    & git @args
    if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed ($LASTEXITCODE)" }
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw "git is not on PATH." }
if (-not (Test-Path .git)) { throw "Not a git checkout: $(Get-Location)" }
if (git status --porcelain --untracked-files=no) { throw "Uncommitted changes. Commit or stash them first." }

$b = if ($Back) { "main" } else { "stable" }
$rb = "$Remote/$b"
$spec = "+refs/heads/${b}:refs/remotes/$rb"

# Single-branch clones only fetch main; add the branch so the updater's `git fetch origin <branch>` keeps origin/<branch> fresh.
$specs = @(git config --get-all "remote.$Remote.fetch")
if (($specs -notcontains $spec) -and ($specs -notcontains "+refs/heads/*:refs/remotes/$Remote/*")) {
    G config --add "remote.$Remote.fetch" $spec
}

& git fetch $Remote $spec
if ($LASTEXITCODE -ne 0) {
    if ($Back) { throw "Couldn't fetch $rb." }
    throw "Couldn't fetch $rb. It appears after the first published release (see docs/HUB.md)."
}

& git show-ref --verify --quiet "refs/heads/$b"
if ($LASTEXITCODE -eq 0) {
    $local = [int](git rev-list --count "$rb..$b")
    if ($local -gt 0 -and -not $Force) {
        throw "Local $b has $local commit(s) not on $rb. Push them, or rerun with -Force to drop them."
    }
}

G checkout -B $b $rb
G branch "--set-upstream-to=$rb" $b
$sha = (git rev-parse --short HEAD).Trim()
if ($Back) {
    Write-Host "Back on main ($sha). Atelier will offer every update pushed to main." -ForegroundColor Green
} else {
    Write-Host "On stable ($sha). Atelier will only offer updates when a release is published." -ForegroundColor Green
}
Write-Host "Restart Atelier to load this version."
