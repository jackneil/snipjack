<#
.SYNOPSIS
Build Jacked Magic Snipper for Windows: the app folder, its zip and the installer, all in dist\.

.DESCRIPTION
One command, from any folder:
    scripts\build_windows.ps1 [-Python <python.exe>] [-NoSign] [-Iscc <ISCC.exe>]

1. Makes (or reuses) a build venv in build\venv-windows from -Python, with requirements.txt and
   packaging\windows\build-requirements.txt installed.
2. Empties dist\ and runs PyInstaller on packaging\windows\snipper.spec, then checks every
   PyWinRT table made it into the app folder (Copy as text needs them).
3. Signs the exe with scripts\sign_windows.ps1 (it says "Signing skipped: not set up yet" until
   signing is configured; -NoSign leaves it out altogether).
4. Zips the app folder as dist\JackedMagicSnipper-windows.zip.
5. Compiles packaging\windows\installer.iss with Inno Setup 6 into dist\JackedMagicSnipper-Setup.exe,
   and signs that too.
6. Prints the SHA-256 of each artifact and writes them to dist\SHA256SUMS.txt.

Needs PowerShell 7 (pwsh), which is what CI runs it with.
#>
#Requires -Version 7.0
[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$NoSign,
    [string]$Iscc = $env:SNIPPER_ISCC
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 3

$Repo = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Repo "dist"
$Build = Join-Path $Repo "build"
$Venv = Join-Path $Build "venv-windows"
$Packaging = Join-Path $Repo "packaging\windows"

function Invoke-Native {
    # Run a program and stop the build when it fails (PowerShell doesn't stop on an exit code by itself).
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with $LASTEXITCODE"
    }
}

function Find-Iscc {
    param([string]$Given)
    if ($Given) {
        if (Test-Path -LiteralPath $Given) { return $Given }
        throw "Inno Setup's compiler isn't at $Given"
    }
    $onPath = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    $places = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    )
    foreach ($place in $places) {
        if ($place -and (Test-Path -LiteralPath $place)) { return $place }
    }
    throw "Inno Setup 6 isn't installed. Install it with: winget install --id JRSoftware.InnoSetup -e --scope user"
}

$iscc = Find-Iscc $Iscc

# 1. the build venv
$venvPython = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "Making the build venv in $Venv"
    Invoke-Native $Python @("-m", "venv", $Venv)
}
Invoke-Native $venvPython @("-m", "pip", "install", "--disable-pip-version-check", "--quiet",
    "-r", (Join-Path $Repo "requirements.txt"), "-r", (Join-Path $Packaging "build-requirements.txt"))

$names = @{}
foreach ($line in (& $venvPython (Join-Path $Packaging "names.py"))) {
    $key, $value = $line -split "=", 2
    $names[$key] = $value
}
if ($LASTEXITCODE -ne 0 -or -not $names["AppVersion"]) { throw "Couldn't read the app's names and version" }
Write-Host "Building $($names['AppName']) $($names['AppVersion'])"

# 2. the app folder
if (Test-Path -LiteralPath $Dist) { Remove-Item -LiteralPath $Dist -Recurse -Force }
New-Item -ItemType Directory -Path $Dist | Out-Null
# PyInstaller looks for the DLLs a module needs along PATH, so a Tcl from some other Python on
# PATH can end up in the app beside this Python's Tcl scripts, and Tk then refuses to start.
# PyInstaller sees only this Python's own folders and Windows'.
$basePrefix = (& $venvPython -c "import sys; print(sys.base_prefix)").Trim()
$buildPath = @((Join-Path $Venv "Scripts"), $basePrefix, (Join-Path $basePrefix "DLLs"),
               (Join-Path $basePrefix "Library\bin"), (Join-Path $env:SystemRoot "System32"), $env:SystemRoot) |
    Where-Object { Test-Path -LiteralPath $_ }
$savedPath = $env:PATH
$env:PATH = $buildPath -join ";"
try {
    Invoke-Native $venvPython @("-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--distpath", $Dist, "--workpath", (Join-Path $Build "pyinstaller"), (Join-Path $Packaging "snipper.spec"))
} finally {
    $env:PATH = $savedPath
}

$appDir = Join-Path $Dist $names["AppName"]
$exe = Join-Path $appDir $names["AppExe"]
if (-not (Test-Path -LiteralPath $exe)) { throw "PyInstaller made no $exe" }

# Tcl's DLL and its scripts must be the same version, or the app can't open a window
$internal = Join-Path $appDir "_internal"
$tclDll = Get-ChildItem -LiteralPath $internal -Filter "tcl*.dll" | Where-Object { $_.Name -match '^tcl\d+t?\.dll$' } |
    Select-Object -First 1
$initTcl = Join-Path $internal "_tcl_data\init.tcl"
if (-not $tclDll -or -not (Test-Path -LiteralPath $initTcl)) { throw "The app folder has no Tcl, so it can't open a window" }
$wantTcl = (Select-String -LiteralPath $initTcl -Pattern 'package require -exact Tcl (\S+)').Matches[0].Groups[1].Value
$haveTcl = $tclDll.VersionInfo.FileVersion
if ($haveTcl -ne $wantTcl) { throw "The app's $($tclDll.Name) is Tcl $haveTcl but its scripts need $wantTcl" }
Write-Host "Tcl in the app: $haveTcl"

$tables = & $venvPython -c "import importlib.metadata as m; print('\n'.join(str(f).replace('\\', '/') for d in m.distributions() for f in (d.files or []) if f.name == '_table.pywinrt'))"
if ($LASTEXITCODE -ne 0) { throw "Couldn't list the PyWinRT tables" }
$missing = @($tables | Where-Object { $_ -and -not (Test-Path -LiteralPath (Join-Path $appDir "_internal\$_")) })
if (@($tables).Count -lt 6 -or $missing.Count -gt 0) {
    throw "The app folder is missing PyWinRT tables, so Copy as text would fail: $($missing -join ', ')"
}
Write-Host "PyWinRT tables in the app: $(@($tables).Count)"

# 3. sign the exe before it goes into the zip and the installer
$sign = Join-Path $PSScriptRoot "sign_windows.ps1"
if (-not $NoSign) { & $sign -Files $exe; if ($LASTEXITCODE -ne 0) { throw "Signing the exe failed" } }

# 4. the zip
$zip = Join-Path $Dist "JackedMagicSnipper-windows.zip"
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($appDir, $zip, [System.IO.Compression.CompressionLevel]::Optimal, $true)

# 5. the installer
$isccArgs = @("/Q", "/O$Dist")
foreach ($key in @("AppName", "AppVersion", "AppNumVersion", "AppExe", "AppUserModelId", "RunValueName", "AppMutex",
                   "DataFolder")) {
    $isccArgs += "/D$key=$($names[$key])"
}
$isccArgs += "/DSourceDir=$appDir"
$icon = Join-Path $Build "pyinstaller\snipper\icon\snipper.ico"  # the spec draws it there (workpath\icon)
if (-not (Test-Path -LiteralPath $icon)) { throw "The spec made no icon at $icon" }
$isccArgs += "/DIconFile=$icon"
$isccArgs += (Join-Path $Packaging "installer.iss")
Invoke-Native $iscc $isccArgs
$setup = Join-Path $Dist "JackedMagicSnipper-Setup.exe"
if (-not (Test-Path -LiteralPath $setup)) { throw "Inno Setup made no $setup" }
if (-not $NoSign) { & $sign -Files $setup; if ($LASTEXITCODE -ne 0) { throw "Signing the installer failed" } }

# 6. checksums
$sums = foreach ($file in @($exe, $zip, $setup)) {
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLower()
    "$hash  $(Split-Path -Leaf $file)"
}
Set-Content -LiteralPath (Join-Path $Dist "SHA256SUMS.txt") -Value $sums -Encoding ascii
foreach ($line in $sums) { Write-Host "SHA-256 $line" }
