<#
.SYNOPSIS
    Build a clean, shareable portable release of MediaDock into release\.

.DESCRIPTION
    Never touches personal dist\MediaDock\ data. Runs pytest, builds into
    release\MediaDock\ using PyInstaller, verifies required binaries and
    absence of personal user data, copies end-user docs/licenses, and creates
    a portable .zip archive with SHA-256 checksum.

.PARAMETER Version
    Release version label used in the zip filename (default: 1.0.5).

.PARAMETER SkipTests
    Skip running pytest before building.

.PARAMETER AzureTrustedSigningMetadata
    Optional path to an Azure Trusted Signing metadata JSON file (for use with
    signtool.exe + Azure Artifact Signing dlib when configured in CI/release host).
#>
[CmdletBinding()]
param(
    [string]$Version = "1.0.5",
    [switch]$SkipTests,
    [string]$AzureTrustedSigningMetadata = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PyInstaller = Join-Path $ProjectRoot ".venv\Scripts\pyinstaller.exe"
$PytestExe = Join-Path $ProjectRoot ".venv\Scripts\pytest.exe"
$SpecFile = Join-Path $ProjectRoot "build.spec"
$ToolDir = Join-Path $ProjectRoot "tool"

$ReleaseRoot = Join-Path $ProjectRoot "release"
$WorkDir = Join-Path $ReleaseRoot "_work"
$AppDir = Join-Path $ReleaseRoot "MediaDock"
$ExePath = Join-Path $AppDir "MediaDock.exe"
$ZipName = "MediaDock-v$Version-win64-portable.zip"
$ZipPath = Join-Path $ReleaseRoot $ZipName

$RequiredTools = @("ffmpeg.exe", "ffprobe.exe", "deno.exe")
$ForbiddenDataItems = @("app.db", "app.db-wal", "app.db-shm", "config.json", "download", "downloads", "logs")
$ReleaseDocs = @("HUONG_DAN.txt", "GUIDE_EN.txt", "LICENSE", "THIRD_PARTY_NOTICES.md")
if (Test-Path (Join-Path $ProjectRoot "docs\CODE_SIGNING.md")) {
    # Optional signing documentation stays in repo docs/; end-user guides cover SmartScreen.
}

$StartTime = Get-Date

function Write-Info { param([string]$Message) Write-Output "[INFO] $Message" }
function Write-Ok   { param([string]$Message) Write-Output "[OK] $Message" }

Push-Location $ProjectRoot
try {
    Write-Info "Building clean portable release v$Version into release\"

    if (-not (Test-Path $PyInstaller)) {
        throw "PyInstaller not found at $PyInstaller. Install requirements-dev.txt first."
    }
    if (-not (Test-Path $SpecFile)) {
        throw "Spec file not found at $SpecFile."
    }

    foreach ($tool in $RequiredTools) {
        $toolPath = Join-Path $ToolDir $tool
        if (-not (Test-Path $toolPath)) {
            throw "Required tool missing in tool\: $tool"
        }
    }
    Write-Ok ("All required tools present: " + ($RequiredTools -join ", "))

    if (-not $SkipTests) {
        if (Test-Path $PytestExe) {
            Write-Info "Running pytest..."
            & $PytestExe -q
            if ($LASTEXITCODE -ne 0) {
                throw "Tests failed (exit code $LASTEXITCODE)."
            }
            Write-Ok "All tests passed"
        }
        else {
            throw "pytest.exe not found at $PytestExe."
        }
    }

    if (Test-Path $AppDir) {
        Write-Info "Cleaning previous release\MediaDock\..."
        Remove-Item -Path $AppDir -Recurse -Force
    }
    if (Test-Path $WorkDir) {
        Remove-Item -Path $WorkDir -Recurse -Force
    }
    if (Test-Path $ZipPath) {
        Remove-Item -Path $ZipPath -Force
    }
    New-Item -ItemType Directory -Path $ReleaseRoot -Force | Out-Null

    Write-Info "Running PyInstaller (isolated release output)..."
    & $PyInstaller $SpecFile --noconfirm --clean --distpath $ReleaseRoot --workpath $WorkDir
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }

    if (-not (Test-Path $ExePath)) {
        throw "Expected executable missing: $ExePath"
    }

    # Copy end-user documentation and license notices
    foreach ($doc in $ReleaseDocs) {
        $src = Join-Path $ProjectRoot $doc
        if (-not (Test-Path $src)) {
            throw "Release doc missing: $src"
        }
        Copy-Item -Path $src -Destination (Join-Path $AppDir $doc) -Force
    }
    Write-Ok ("Copied release docs: " + ($ReleaseDocs -join ", "))

    # Optional Authenticode code signing (never stores secrets in repo)
    $signPfxPath = $env:SIGN_PFX_PATH
    $signPfxPass = $env:SIGN_PFX_PASSWORD
    $timestampUrl = if ($env:SIGN_TIMESTAMP_URL) { $env:SIGN_TIMESTAMP_URL } else { "http://timestamp.digicert.com" }
    $signtoolCmd = Get-Command "signtool.exe" -ErrorAction SilentlyContinue

    if ($AzureTrustedSigningMetadata) {
        if (-not $signtoolCmd) {
            throw "signtool.exe is required for Azure Trusted Signing. Install Windows SDK first."
        }
        Write-Info "Signing executable with Azure Trusted Signing..."
        $dlibPath = $env:AZURE_TRUSTED_SIGNING_DLIB
        if (-not $dlibPath -or -not (Test-Path $dlibPath)) {
            throw "Set AZURE_TRUSTED_SIGNING_DLIB to the Azure.CodeSigning.Dlib.dll path."
        }
        & $signtoolCmd.Source sign /v /fd SHA256 /tr $timestampUrl /td SHA256 /dlib $dlibPath /dmdf $AzureTrustedSigningMetadata $ExePath
        if ($LASTEXITCODE -ne 0) {
            throw "Azure Trusted Signing failed with exit code $LASTEXITCODE."
        }
        Write-Ok "Signed $ExePath via Azure Trusted Signing"
    }
    elseif ($signPfxPath -and (Test-Path $signPfxPath)) {
        Write-Info "Signing executable with PFX certificate..."
        if ($signtoolCmd) {
            $stArgs = @("sign", "/fd", "SHA256", "/tr", $timestampUrl, "/td", "SHA256", "/f", $signPfxPath)
            if ($signPfxPass) {
                $stArgs += @("/p", $signPfxPass)
            }
            $stArgs += $ExePath
            & $signtoolCmd.Source @stArgs
            if ($LASTEXITCODE -ne 0) {
                throw "signtool PFX signing failed with exit code $LASTEXITCODE."
            }
        }
        else {
            $secPass = if ($signPfxPass) { ConvertTo-SecureString $signPfxPass -AsPlainText -Force } else { $null }
            $cert = if ($secPass) {
                New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($signPfxPath, $secPass)
            } else {
                New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($signPfxPath)
            }
            $sig = Set-AuthenticodeSignature -FilePath $ExePath -Certificate $cert -HashAlgorithm SHA256 -TimestampServer $timestampUrl
            if ($sig.Status -ne "Valid") {
                Write-Warning "[WARN] Authenticode signature status: $($sig.Status) ($($sig.StatusMessage))"
            }
        }
        Write-Ok "Signed $ExePath via PFX certificate"
    }
    else {
        Write-Warning "[WARN] No code-signing credentials provided (SIGN_PFX_PATH or -AzureTrustedSigningMetadata). Building UNSIGNED release; users may see Windows SmartScreen prompt. See docs\CODE_SIGNING.md."
    }

    # Verify bundled binaries and assets
    $internalTool = Join-Path $AppDir "_internal\tool"
    foreach ($tool in $RequiredTools) {
        if (-not (Test-Path (Join-Path $internalTool $tool))) {
            throw "Bundled tool missing from release: $internalTool\$tool"
        }
    }
    $expectedAssets = @(
        "_internal\styles\dark.qss",
        "_internal\styles\light.qss",
        "_internal\resources\app_icon.ico",
        "_internal\resources\ui_check_white.svg",
        "_internal\resources\ui_chevron_down_dark.svg",
        "_internal\resources\ui_chevron_down_light.svg",
        "_internal\resources\ui_chevron_up_dark.svg",
        "_internal\resources\ui_chevron_up_light.svg",
        "_internal\PyQt6\Qt6\bin\Qt6Svg.dll",
        "_internal\PyQt6\Qt6\plugins\imageformats\qsvg.dll",
        "_internal\PyQt6\Qt6\plugins\iconengines\qsvgicon.dll",
        "_internal\yt_dlp_ejs"
    )
    foreach ($rel in $expectedAssets) {
        if (-not (Test-Path (Join-Path $AppDir $rel))) {
            throw "Expected bundled asset missing: $rel"
        }
    }

    # Verify zero personal user data or signing secrets leaked into release directory
    $allForbidden = $ForbiddenDataItems + @("*.pfx", "*.p12", "*.key")
    foreach ($item in $allForbidden) {
        if (Get-ChildItem -Path $AppDir -Filter $item -Force -ErrorAction SilentlyContinue) {
            throw "Personal/runtime data or key detected in release folder: $item"
        }
    }
    Write-Ok "Verified release bundle integrity and zero personal data"

    # Remove PyInstaller work directory so release\ stays clean
    if (Test-Path $WorkDir) {
        Remove-Item -Path $WorkDir -Recurse -Force
    }

    # Compress portable folder into zip preserving top-level MediaDock\ directory
    Write-Info "Creating portable archive: $ZipName ..."
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $AppDir,
        $ZipPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )

    $zipInfo = Get-Item $ZipPath
    $zipSizeMB = [math]::Round($zipInfo.Length / 1MB, 2)
    $sha256 = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLower()
    $elapsed = [math]::Round(((Get-Date) - $StartTime).TotalSeconds, 1)

    $shaFile = "$ZipPath.sha256"
    "$sha256 *$ZipName" | Set-Content -Path $shaFile -Encoding ascii

    Write-Ok "Release completed in ${elapsed}s"
    Write-Output "  Folder : $AppDir"
    Write-Output "  Archive: $ZipPath ($zipSizeMB MB)"
    Write-Output "  SHA256 : $sha256"
    Write-Output "  Check  : $shaFile"
    exit 0
}
catch {
    Write-Output "[!] Release error: $_"
    exit 1
}
finally {
    Pop-Location
}
