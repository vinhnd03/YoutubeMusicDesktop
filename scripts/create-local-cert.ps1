<#
.SYNOPSIS
    Create a local self-signed Code Signing certificate for personal testing only.

.DESCRIPTION
    WARNING: A self-signed certificate does NOT remove Windows Defender SmartScreen
    warnings on OTHER users' computers. It only signs builds for testing or trusted
    personal machines where you explicitly import the exported .cer file.
    For public releases, use Azure Trusted Signing or a publicly trusted CA cert.
#>
[CmdletBinding()]
param(
    [string]$Subject = "CN=YouTube Music Desktop Local Dev",
    [string]$OutputDir = "certs",
    [int]$ValidYears = 2
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Warning "Self-signed certificates do NOT clear SmartScreen/Defender warnings on other users' PCs."
Write-Warning "Use only for local testing. See docs\CODE_SIGNING.md for public release signing."

$resolvedOut = Join-Path (Get-Location) $OutputDir
New-Item -ItemType Directory -Path $resolvedOut -Force | Out-Null

$cert = New-SelfSignedCertificate `
    -Type CodeSigningCert `
    -Subject $Subject `
    -KeyAlgorithm RSA `
    -KeyLength 2048 `
    -HashAlgorithm SHA256 `
    -NotAfter (Get-Date).AddYears($ValidYears) `
    -CertStoreLocation "Cert:\CurrentUser\My"

$cerPath = Join-Path $resolvedOut "ytmusic-local-dev.cer"
Export-Certificate -Cert $cert -FilePath $cerPath -Force | Out-Null

$pfxPath = Join-Path $resolvedOut "ytmusic-local-dev.pfx"
$pwdSecure = Read-Host "Enter a password to protect local PFX ($pfxPath)" -AsSecureString
Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $pwdSecure -Force | Out-Null

Write-Output ""
Write-Output "[OK] Created self-signed cert:"
Write-Output "  Thumbprint : $($cert.Thumbprint)"
Write-Output "  Public CER : $cerPath"
Write-Output "  Private PFX: $pfxPath (git-ignored — NEVER commit or share)"
Write-Output ""
Write-Output "To trust locally on THIS PC only (requires Administrator PowerShell):"
Write-Output "  Import-Certificate -FilePath `"$cerPath`" -CertStoreLocation Cert:\LocalMachine\Root"
Write-Output "  Import-Certificate -FilePath `"$cerPath`" -CertStoreLocation Cert:\LocalMachine\TrustedPublisher"
Write-Output ""
Write-Output "To test-sign a local release:"
Write-Output "  `$env:SIGN_PFX_PATH = `"$pfxPath`""
Write-Output "  `$env:SIGN_PFX_PASSWORD = `"<your-password>`""
Write-Output "  .\release.ps1 -Version 1.0.2"
