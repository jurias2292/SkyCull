<#
.SYNOPSIS
    Build SkyCull as a standalone offline Windows 11 onedir executable (dist\SkyCull\SkyCull.exe)
    while preserving any existing dist\SkyCull\data\ directory (profiles, presets, skycull.db, goals, cache).
#>
param(
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

function Resolve-Python {
    param([string]$Requested)
    if ($Requested -and (Test-Path $Requested)) {
        return $Requested
    }
    $localVenv = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $localVenv) {
        return $localVenv
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps*") {
        return $cmd.Source
    }
    $condaBase = Join-Path $env:USERPROFILE "anaconda3\python.exe"
    if (Test-Path $condaBase) {
        return $condaBase
    }
    $minicondaBase = Join-Path $env:USERPROFILE "miniconda3\python.exe"
    if (Test-Path $minicondaBase) {
        return $minicondaBase
    }
    throw "Could not locate a Python interpreter with PyInstaller installed. Pass -PythonExe <path>."
}

$py = Resolve-Python -Requested $PythonExe
$pyPrefix = (& $py -c "import sys; print(sys.prefix)").Trim()
Write-Host "Using Python: $py (prefix: $pyPrefix)" -ForegroundColor Cyan

# Ensure Conda/Anaconda Library\bin and Qt6 DLL directories are on PATH so PyInstaller bundles Qt6/PySide6 DLLs cleanly
$extraDllDirs = @(
    $pyPrefix,
    (Join-Path $pyPrefix "DLLs"),
    (Join-Path $pyPrefix "Library\bin"),
    (Join-Path $pyPrefix "Library\lib\qt6\bin"),
    (Join-Path $pyPrefix "Library\mingw-w64\bin")
) | Where-Object { Test-Path $_ }

if ($extraDllDirs.Count -gt 0) {
    $env:PATH = (($extraDllDirs -join ";") + ";" + $env:PATH)
}

# Refuse to start a rebuild if SkyCull.exe is currently running (prevents Windows file locks on dist\SkyCull)
$runningProc = Get-Process -Name "SkyCull" -ErrorAction SilentlyContinue
if ($runningProc) {
    throw "SkyCull.exe is currently running (PID $($runningProc.Id -join ', ')). Please close SkyCull before rebuilding."
}

# Preserve existing user data (profiles, presets, skycull.db, session goals, cache, logs) across rebuilds!
$distDir = Join-Path $RepoRoot "dist\SkyCull"
$distDataDir = Join-Path $distDir "data"
$backupRoot = Join-Path $RepoRoot ("build\_preserved_data_" + (Get-Date -Format "yyyyMMdd_HHmmss"))
$backupDataDir = Join-Path $backupRoot "data"
$hasBackup = $false

if (Test-Path $distDataDir) {
    Write-Host "Backing up existing user data ($distDataDir) -> $backupDataDir" -ForegroundColor Yellow
    New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
    Copy-Item -Path $distDataDir -Destination $backupDataDir -Recurse -Force
    if (-not (Test-Path $backupDataDir)) {
        throw "Failed to back up existing dist\SkyCull\data before rebuild — aborting safely."
    }
    $hasBackup = $true
}

$buildSucceeded = $false
try {
    & $py -m PyInstaller --clean --noconfirm (Join-Path $RepoRoot "SkyCull.spec")
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed with exit code $LASTEXITCODE."
    }

    $exePath = Join-Path $distDir "SkyCull.exe"
    if (-not (Test-Path $exePath)) {
        throw "Expected executable not found at $exePath"
    }
    $buildSucceeded = $true
}
finally {
    if ($hasBackup) {
        New-Item -ItemType Directory -Path $distDataDir -Force | Out-Null
        Write-Host "Restoring preserved user data -> $distDataDir" -ForegroundColor Green
        Copy-Item -Path (Join-Path $backupDataDir "*") -Destination $distDataDir -Recurse -Force
        if ($buildSucceeded -and (Test-Path $distDataDir)) {
            Remove-Item -Path $backupRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host ""
Write-Host "Build succeeded: $(Join-Path $distDir 'SkyCull.exe')" -ForegroundColor Green
if ($hasBackup) {
    Write-Host "Preserved existing dist\SkyCull\data\ (profiles, presets, skycull.db, goals, cache) untouched." -ForegroundColor Cyan
} else {
    Write-Host "Portable runtime data will be created in dist\SkyCull\data\ on first launch." -ForegroundColor DarkGray
}
