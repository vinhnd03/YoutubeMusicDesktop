<#
.SYNOPSIS
    Build YouTube Music Desktop into dist\YTMusicDesktop\ using PyInstaller.

.DESCRIPTION
    Checks prerequisites, optionally runs pytest, backs up portable user data
    inside dist\YTMusicDesktop\ (if present), rebuilds from build.spec, and
    restores the user data so future rebuilds do not wipe history or downloads.

.PARAMETER Clean
    Remove build\ and dist\ before running PyInstaller (portable user data in
    dist\YTMusicDesktop\ is still preserved unless -ResetData is also passed).

.PARAMETER ResetData
    Do not preserve app.db, config.json, downloads\, or logs\ when cleaning.

.PARAMETER SkipTests
    Skip running pytest before building.

.PARAMETER Launch
    Start dist\YTMusicDesktop\YTMusicDesktop.exe after a successful build.
#>
[CmdletBinding()]
param(
    [switch]$Clean,
    [switch]$ResetData,
    [switch]$SkipTests,
    [switch]$Launch
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PyInstaller = Join-Path $ProjectRoot ".venv\Scripts\pyinstaller.exe"
$PytestExe = Join-Path $ProjectRoot ".venv\Scripts\pytest.exe"
$SpecFile = Join-Path $ProjectRoot "build.spec"
$BuildDir = Join-Path $ProjectRoot "build"
$DistDir = Join-Path $ProjectRoot "dist"
$AppDistDir = Join-Path $DistDir "YTMusicDesktop"
$ExePath = Join-Path $AppDistDir "YTMusicDesktop.exe"
$ToolDir = Join-Path $ProjectRoot "tool"
$BackupDir = Join-Path $ProjectRoot ".build_data_backup"
$UserDataItems = @("app.db", "app.db-wal", "app.db-shm", "config.json", "download", "downloads", "logs")

$StartTime = Get-Date
$BackedUpItems = @()

function Write-Info {
    param([string]$Message)
    Write-Output "[INFO] $Message"
}

function Write-Ok {
    param([string]$Message)
    Write-Output "[OK] $Message"
}

function Write-WarnMsg {
    param([string]$Message)
    Write-Warning "[WARN] $Message"
}

function Restore-UserData {
    if (-not (Test-Path $BackupDir)) {
        return
    }
    if (-not (Test-Path $AppDistDir)) {
        New-Item -ItemType Directory -Path $AppDistDir -Force | Out-Null
    }
    foreach ($item in $BackedUpItems) {
        $src = Join-Path $BackupDir $item
        $dst = Join-Path $AppDistDir $item
        if (Test-Path $src) {
            if (Test-Path $dst) {
                Remove-Item -Path $dst -Recurse -Force
            }
            Move-Item -Path $src -Destination $dst -Force
        }
    }
    $remaining = @(Get-ChildItem -Path $BackupDir -Force -ErrorAction SilentlyContinue)
    if ($remaining.Count -eq 0) {
        Remove-Item -Path $BackupDir -Force -ErrorAction SilentlyContinue
    }
}

Push-Location $ProjectRoot
try {
    Write-Info "Project root: $ProjectRoot"

    if (-not (Test-Path $PyInstaller)) {
        throw "PyInstaller not found at $PyInstaller. Install requirements-dev.txt in .venv first."
    }
    if (-not (Test-Path $SpecFile)) {
        throw "Spec file not found at $SpecFile."
    }

    $running = @(Get-Process -Name "YTMusicDesktop" -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        throw "YTMusicDesktop.exe is currently running. Close it before building."
    }

    $ffmpegPath = Join-Path $ToolDir "ffmpeg.exe"
    $ffprobePath = Join-Path $ToolDir "ffprobe.exe"
    if ((-not (Test-Path $ffmpegPath)) -or (-not (Test-Path $ffprobePath))) {
        Write-WarnMsg "ffmpeg.exe or ffprobe.exe missing in tool\. Build will succeed, but downloads require FFmpeg on PATH or in Settings."
    }
    else {
        Write-Ok "Found bundled FFmpeg/FFprobe in tool\"
    }

    $denoCmd = Get-Command "deno" -ErrorAction SilentlyContinue
    $nodeCmd = Get-Command "node" -ErrorAction SilentlyContinue
    if ($denoCmd) {
        Write-Ok "JS runtime detected: deno"
    }
    elseif ($nodeCmd) {
        Write-Ok "JS runtime detected: node"
    }
    else {
        Write-WarnMsg "No JS runtime (deno/node) found on PATH. YouTube downloads may hit HTTP 403."
    }

    if (-not $SkipTests) {
        if (Test-Path $PytestExe) {
            Write-Info "Running pytest..."
            & $PytestExe -q
            if ($LASTEXITCODE -ne 0) {
                throw "Tests failed (exit code $LASTEXITCODE). Fix errors or pass -SkipTests."
            }
            Write-Ok "All tests passed"
        }
        else {
            Write-WarnMsg "pytest.exe not found at $PytestExe; skipping tests."
        }
    }

    if ((Test-Path $AppDistDir) -and (-not $ResetData)) {
        $existingData = @()
        foreach ($item in $UserDataItems) {
            $candidate = Join-Path $AppDistDir $item
            if (Test-Path $candidate) {
                $existingData += $item
            }
        }
        if ($existingData.Count -gt 0) {
            Write-Info "Backing up portable user data from dist\YTMusicDesktop\..."
            if (Test-Path $BackupDir) {
                throw "Backup directory already exists at $BackupDir. Remove or inspect it first."
            }
            New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
            foreach ($item in $existingData) {
                $src = Join-Path $AppDistDir $item
                $dst = Join-Path $BackupDir $item
                Move-Item -Path $src -Destination $dst -Force
                $BackedUpItems += $item
            }
            Write-Ok ("Backed up: " + ($BackedUpItems -join ", "))
        }
    }

    if ($Clean) {
        if (Test-Path $BuildDir) {
            Write-Info "Removing build\..."
            Remove-Item -Path $BuildDir -Recurse -Force
        }
        if (Test-Path $DistDir) {
            Write-Info "Removing dist\..."
            Remove-Item -Path $DistDir -Recurse -Force
        }
    }

    Write-Info "Running PyInstaller..."
    $pyiArgs = @($SpecFile, "--noconfirm")
    if ($Clean) {
        $pyiArgs += "--clean"
    }
    & $PyInstaller @pyiArgs
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }

    if (-not (Test-Path $ExePath)) {
        throw "Expected executable not found after build: $ExePath"
    }

    Restore-UserData
    $BackedUpItems = @()

    $elapsed = ((Get-Date) - $StartTime).TotalSeconds
    $elapsedText = "{0:N1}" -f $elapsed
    Write-Ok "Build completed in ${elapsedText}s: $ExePath"

    if ($Launch) {
        Write-Info "Launching YTMusicDesktop.exe..."
        Start-Process -FilePath $ExePath -WorkingDirectory $AppDistDir | Out-Null
    }

    exit 0
}
catch {
    if ($BackedUpItems.Count -gt 0) {
        Write-WarnMsg "Build failed; restoring backed up user data..."
        Restore-UserData
    }
    Write-Output "[!] Build error: $_"
    exit 1
}
finally {
    Pop-Location
}
