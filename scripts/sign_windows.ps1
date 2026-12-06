<#
.SYNOPSIS
Sign Windows files with Azure Artifact Signing (the service formerly called Trusted Signing).

.DESCRIPTION
    scripts\sign_windows.ps1 -Files <file> [<file> ...] [-Metadata <metadata.json>] [-Dlib <dll>]
                             [-SignTool <signtool.exe>] [-DryRun]

Uses signtool.exe from the Windows SDK with the Artifact Signing dlib
(Azure.CodeSigning.Dlib.dll, from the NuGet package Microsoft.ArtifactSigning.Client or the
winget package Microsoft.Azure.ArtifactSigningClientTools), following
https://learn.microsoft.com/azure/artifact-signing/how-to-signing-integrations

Set up, once per signing PC (nothing here is ever committed):
  - metadata.json with Endpoint, CodeSigningAccountName and CertificateProfileName; give its
    path with -Metadata or the SNIPPER_SIGNING_METADATA environment variable
  - the dlib: -Dlib or SNIPPER_SIGNING_DLIB, else the x64 dlib is looked for where the
    Artifact Signing Client Tools install it
  - signtool: -SignTool or SNIPPER_SIGNTOOL, else the newest x64 one in the Windows SDK
  - sign in with `az login` as someone with the Artifact Signing Certificate Profile Signer role;
    the dlib picks that session up (DefaultAzureCredential)

With no metadata path set it prints "Signing skipped: not set up yet" and exits 0, so a build
works before signing is set up. A path that is set but wrong is an error. -DryRun prints the
exact signtool command and runs nothing. Needs PowerShell 7 (pwsh).
#>
#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string[]]$Files,
    [string]$Metadata = $env:SNIPPER_SIGNING_METADATA,
    [string]$Dlib = $env:SNIPPER_SIGNING_DLIB,
    [string]$SignTool = $env:SNIPPER_SIGNTOOL,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 3

$TimestampUrl = "http://timestamp.acs.microsoft.com"
$MetadataKeys = @("Endpoint", "CodeSigningAccountName", "CertificateProfileName")

function Stop-Signing([string]$Why) {
    Write-Host "Signing failed: $Why"
    exit 1
}

if (-not $Metadata) {
    Write-Host "Signing skipped: not set up yet"
    exit 0
}

# the metadata file: there, readable, and with the three values the service needs
if (-not (Test-Path -LiteralPath $Metadata -PathType Leaf)) { Stop-Signing "there's no metadata file at $Metadata" }
try {
    $meta = Get-Content -LiteralPath $Metadata -Raw | ConvertFrom-Json
} catch {
    Stop-Signing "$Metadata isn't valid JSON"
}
foreach ($key in $MetadataKeys) {
    if (-not ($meta.PSObject.Properties.Name -contains $key) -or -not "$($meta.$key)".Trim()) {
        Stop-Signing "$Metadata has no $key"
    }
}

# signtool: given, or the newest x64 one in the Windows SDK
if (-not $SignTool) {
    $kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    $found = Get-ChildItem -Path $kits -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.Directory.Name -eq "x64" } |
        Sort-Object { [version]$_.Directory.Parent.Name } -Descending -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($found) { $SignTool = $found.FullName }
}
if (-not $SignTool -or -not (Test-Path -LiteralPath $SignTool)) {
    if ($DryRun) { $SignTool = "signtool.exe" } else { Stop-Signing "signtool.exe wasn't found; install the Windows SDK signing tools or set SNIPPER_SIGNTOOL" }
}

# the dlib: given, or where the Artifact Signing Client Tools put it
if (-not $Dlib) {
    $roots = @((Join-Path $env:LOCALAPPDATA "Microsoft"), (Join-Path $env:ProgramFiles "Microsoft"),
               (Join-Path ${env:ProgramFiles(x86)} "Microsoft"))
    $found = Get-ChildItem -Path $roots -Filter Azure.CodeSigning.Dlib.dll -Recurse -Depth 6 -ErrorAction SilentlyContinue |
        Where-Object { $_.Directory.Name -eq "x64" } | Select-Object -First 1
    if ($found) { $Dlib = $found.FullName }
}
if (-not $Dlib -or -not (Test-Path -LiteralPath $Dlib -PathType Leaf)) {
    if ($DryRun) {
        if (-not $Dlib) { $Dlib = "<folder of the Artifact Signing dlib>\x64\Azure.CodeSigning.Dlib.dll" }
        Write-Host "Note: the dlib isn't installed here yet: $Dlib"
    } else {
        Stop-Signing "the Artifact Signing dlib wasn't found; install it (winget install -e --id Microsoft.Azure.ArtifactSigningClientTools) or set SNIPPER_SIGNING_DLIB"
    }
}

foreach ($file in $Files) {
    if (-not $DryRun -and -not (Test-Path -LiteralPath $file -PathType Leaf)) { Stop-Signing "there's no file at $file" }
}

$arguments = @("sign", "/v", "/fd", "SHA256", "/tr", $TimestampUrl, "/td", "SHA256", "/dlib", $Dlib, "/dmdf", $Metadata) + $Files

function Format-Command([string]$Program, [string[]]$Arguments) {
    $quoted = foreach ($a in @($Program) + $Arguments) { if ($a -match '[\s"]') { '"' + $a.Replace('"', '\"') + '"' } else { $a } }
    "& " + ($quoted -join " ")
}

if ($DryRun) {
    Write-Host "Dry run, nothing signed. The command would be:"
    Write-Host (Format-Command $SignTool $arguments)
    exit 0
}

# the dlib signs as whoever `az login` signed in
& az account show --output none 2>$null
if ($LASTEXITCODE -ne 0) { Stop-Signing "there's no Azure sign-in; run az login first" }

& $SignTool @arguments
if ($LASTEXITCODE -ne 0) { Stop-Signing "signtool exited with $LASTEXITCODE" }
foreach ($file in $Files) {
    & $SignTool verify /pa /q $file
    if ($LASTEXITCODE -ne 0) { Stop-Signing "$file doesn't verify after signing" }
    Write-Host "Signed and verified: $file"
}
exit 0
