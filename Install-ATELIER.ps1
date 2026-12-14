param(
    [string]$InstallDir = "$env:LOCALAPPDATA\ATELIER",
    [switch]$NoAutoStart,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$RepoUrl = 'https://github.com/sebasnyc/atelier-of-inquiry.git'
$ZipUrl  = 'https://github.com/sebasnyc/atelier-of-inquiry/archive/refs/heads/main.zip'

Write-Host '=== A.T.E.L.I.E.R. Desktop Companion Installer ===' -ForegroundColor Cyan

function Find-PythonExe {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Python\bin\python.exe'),
        (Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) {
            & $c -c "import sys; assert sys.version_info >= (3, 10)" 2>$null
            if ($LASTEXITCODE -eq 0) { return $c }
        }
    }
    return $null
}

$py = Find-PythonExe
if (-not $py) {
    Write-Host '[1/4] Python 3.10+ not found. Installing via winget...' -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    $py = Find-PythonExe
    if (-not $py) {
        throw 'Python installation finished, but python.exe is not on PATH yet. Please reopen terminal and re-run.'
    }
}

Write-Host "[2/4] Syncing A.T.E.L.I.E.R. repository into $InstallDir..."
New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
$gitCmd = @((Get-Command git.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1),
            'C:\Program Files\Git\cmd\git.exe',
            'C:\Program Files (x86)\Git\cmd\git.exe') | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

$syncedViaGit = $false
if ($gitCmd) {
    if (Test-Path (Join-Path $InstallDir '.git')) {
        & $gitCmd -C $InstallDir -c http.sslBackend=openssl pull --ff-only origin main
        if ($LASTEXITCODE -eq 0) { $syncedViaGit = $true }
    } elseif ((Get-ChildItem -Force $InstallDir | Measure-Object).Count -eq 0) {
        & $gitCmd -c http.sslBackend=openssl clone --branch main $RepoUrl $InstallDir
        if ($LASTEXITCODE -eq 0) { $syncedViaGit = $true }
    }
}

if (-not $syncedViaGit) {
    $tmpZip = Join-Path $env:TEMP 'atelier-main.zip'
    $tmpExt = Join-Path $env:TEMP 'atelier-extract'
    Invoke-WebRequest -UseBasicParsing -Uri $ZipUrl -OutFile $tmpZip
    if (Test-Path $tmpExt) { Remove-Item $tmpExt -Recurse -Force }
    Expand-Archive -Path $tmpZip -DestinationPath $tmpExt -Force
    $rootFolder = Get-ChildItem -Path $tmpExt -Directory | Select-Object -First 1
    Get-ChildItem -Path $rootFolder.FullName -Force | Where-Object {
        $_.Name -notin @('vault', 'papers', 'papers_db.sqlite', 'dist')
    } | Copy-Item -Destination $InstallDir -Recurse -Force
    Remove-Item $tmpZip, $tmpExt -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host '[3/4] Hydrating website knowledge base & creating Windows shortcuts...'
$instArgs = @((Join-Path $InstallDir 'installer.py'), '--in-place')
if ($NoAutoStart) { $instArgs += '--no-autostart' } else { $instArgs += '--autostart' }
if ($NoLaunch) { $instArgs += '--no-launch' }

Push-Location $InstallDir
try {
    & $py @instArgs
    if ($LASTEXITCODE -ne 0) { throw "installer.py exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
}

Write-Host '[4/4] Done! A.T.E.L.I.E.R. Desktop Companion is installed and synchronized with the website.' -ForegroundColor Green
