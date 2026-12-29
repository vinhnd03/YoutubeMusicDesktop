# Code Signing & Windows Defender SmartScreen Guide

## Reality Check: Self-Signed vs. Trusted Certificates

- **Self-signed certificate (free):** Only trusted on machines where you manually import the `.cer` file into `Trusted Root Certification Authorities`. It does **NOT** remove Windows Defender SmartScreen ("Windows protected your PC") or antivirus warnings on **other users' computers**.
- **Publicly trusted certificate (recommended for public releases):**
  1. **Microsoft Azure Trusted Signing (Artifact Signing):** Low monthly cost (~USD \$9.99/mo), cloud HSM-backed, instant SHA-256 signing via `signtool.exe` + `Azure.CodeSigning.Dlib.dll`.
  2. **Commercial OV/EV Code Signing CA:** DigiCert, Sectigo, SSL.com, or Certum Open Source Code Signing (for eligible open-source projects).

## Option A — Public Release Signing (`release.ps1` Env-Var Hook)

Never commit `.pfx`, `.p12`, `.key`, or passwords into Git (`.gitignore` already blocks them).

### Using a CA-issued `.pfx` certificate

```powershell
$env:SIGN_PFX_PATH = "C:\secure\path\codesign.pfx"
$env:SIGN_PFX_PASSWORD = "<secret>"
$env:SIGN_TIMESTAMP_URL = "http://timestamp.digicert.com"
.\release.ps1 -Version 1.0.2
```

`release.ps1` automatically uses `signtool.exe` if installed, or falls back to PowerShell's built-in `Set-AuthenticodeSignature`.

### Using Azure Trusted Signing

1. Install Windows SDK (`signtool.exe`) and the Azure Trusted Signing client library (`Azure.CodeSigning.Dlib.dll`).
2. Set the DLL path and invoke:

```powershell
$env:AZURE_TRUSTED_SIGNING_DLIB = "C:\path\to\Azure.CodeSigning.Dlib.dll"
.\release.ps1 -Version 1.0.2 -AzureTrustedSigningMetadata "C:\path\to\metadata.json"
```

## Option B — Local Testing Only (Self-Signed Cert)

```powershell
.\scripts\create-local-cert.ps1
```

This creates a local cert under `certs\` (git-ignored) and prints Administrator commands to trust it on **your own PC only**.

## Option C — Mitigating False Positives Without a Paid Cert

1. Keep `upx=False` in `build.spec` (already configured — UPX triggers many AV heuristics).
2. Keep PE version metadata clean in `version_info.txt` (updated to `1.0.2.0`).
3. Always distribute the `.zip` alongside its `.sha256` checksum from `release.ps1`.
4. Submit clean release builds for false-positive review at Microsoft Defender Security Intelligence:
   https://www.microsoft.com/wdsi/filesubmission
