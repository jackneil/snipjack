<#
.SYNOPSIS
Build SnipJack for Windows: the app folder, its zip and the installer, all in dist\.

.DESCRIPTION
One command, from any folder:
    scripts\build_windows.ps1 [-Python <python.exe>] [-NoSign] [-Iscc <ISCC.exe>]
    scripts\build_windows.ps1 -Release [-AllowUnsigned] [-Python <python.exe>] [-Iscc <ISCC.exe>]

1. Makes a build venv from -Python and installs packaging\windows\requirements-lock.txt into it
   with pip --require-hashes, so every package (the app's and PyInstaller's) is the exact file
   that was locked. The lock must pin the same versions as requirements.txt and
   packaging\windows\build-requirements.txt; the build stops if it doesn't. A normal build reuses
   build\venv-windows; -Release makes build\venv-release from nothing every time.
2. Empties dist\ and runs PyInstaller on packaging\windows\snipper.spec, then checks every
   PyWinRT table (Copy as text needs them) and certifi's certificate list (the update check needs
   it) made it into the app folder, and runs the built exe with --smoke: it has to say ok.
3. Signs the exe with scripts\sign_windows.ps1. A normal build signs when signing is set up and
   goes on without it ("Signing skipped: not set up yet"); -NoSign leaves it out altogether.
   -Release fails unless the exe really is signed, judged by its Authenticode signature, not by
   the signing script's exit code. -Release -AllowUnsigned builds without a signature on purpose
   and says RELEASE IS UNSIGNED, loudly; a signing setup that is there but broken still fails it.
4. Zips the app folder as dist\SnipJack-windows.zip.
5. Compiles packaging\windows\installer.iss with Inno Setup 6 into dist\SnipJack-Setup.exe. When
   the exe was signed, Inno runs scripts\sign_windows.ps1 on the uninstaller and on Setup as it
   makes them, and stops if either has no signature. Setup is then checked the same way as the exe.
6. Prints the SHA-256 of each artifact and writes them to dist\SHA256SUMS-windows.txt. (A
   release's SHA256SUMS.txt covers the Mac file too: scripts\release_sums.py writes it.)

To change a dependency: edit requirements.txt or build-requirements.txt, then remake the lock
with the uv command at the top of packaging\windows\requirements-lock.txt.

Needs PowerShell 7 (pwsh), which is what CI runs it with.
#>
#Requires -Version 7.0
[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$NoSign,
    [switch]$Release,
    [switch]$AllowUnsigned,
    [string]$Iscc = $env:SNIPPER_ISCC
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 3

$Repo = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Repo "dist"
$Build = Join-Path $Repo "build"
$Packaging = Join-Path $Repo "packaging\windows"
$Lock = Join-Path $Packaging "requirements-lock.txt"
$Venv = if ($Release) { Join-Path $Build "venv-release" } else { Join-Path $Build "venv-windows" }
$script:Unsigned = @()

if ($Release -and $NoSign) { throw "-Release always signs. To build a release without a signature, use -Release -AllowUnsigned." }
if ($AllowUnsigned -and -not $Release) { throw "-AllowUnsigned only goes with -Release." }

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

function Get-Pins {
    # name==version pins in a requirements file, names normalized, Mac-only lines left out
    param([string]$Path)
    $pins = @{}
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match 'sys_platform\s*==\s*"darwin"') { continue }
        if ($line -match '^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)') {
            $pins[($Matches[1].ToLower() -replace '[-_.]+', '-')] = $Matches[2]
        }
    }
    $pins
}

function Assert-LockCurrent {
    $locked = Get-Pins $Lock
    foreach ($source in @((Join-Path $Repo "requirements.txt"), (Join-Path $Packaging "build-requirements.txt"))) {
        $pins = Get-Pins $source
        foreach ($name in $pins.Keys) {
            if (-not $locked.ContainsKey($name) -or $locked[$name] -ne $pins[$name]) {
                $have = if ($locked.ContainsKey($name)) { $locked[$name] } else { "missing" }
                throw ("packaging\windows\requirements-lock.txt is out of date: $name is $($pins[$name]) in " +
                       "$(Split-Path -Leaf $source) but $have in the lock. Remake the lock with the uv command at its top.")
            }
        }
    }
}

function Test-Smoke {
    # The built exe has no console, so --smoke writes its answer to a file; a windowed app that hung
    # on an error dialog would stall the build, hence the time limit.
    param([string]$Exe)
    $out = Join-Path $Build "smoke.txt"
    if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Force }
    $process = Start-Process -FilePath $Exe -ArgumentList @("--smoke", "`"$out`"") -PassThru
    $null = $process.Handle  # keeps the exit code readable after it ends
    if (-not $process.WaitForExit(120000)) {
        $process.Kill()
        throw "The built app didn't finish its --smoke check in 2 minutes"
    }
    $report = if (Test-Path -LiteralPath $out) { (Get-Content -LiteralPath $out -Raw).Trim() } else { "(it wrote nothing)" }
    if ($process.ExitCode -ne 0 -or $report -ne "ok") {
        throw "The built app failed its --smoke check (exit $($process.ExitCode)): $report"
    }
    Write-Host "Smoke check of the built app: ok"
}

function Invoke-Sign {
    param([string]$File)
    if ($NoSign) { return }
    & $sign -Files $File
    if ($LASTEXITCODE -ne 0) { throw "Signing $(Split-Path -Leaf $File) failed" }
    Assert-Signed $File
}

function Assert-Signed {
    # a release is judged by the file's own signature, not by what the signing script said
    param([string]$File)
    if (-not $Release) { return }
    $signature = Get-AuthenticodeSignature -LiteralPath $File
    $status = $signature.Status
    $leaf = Split-Path -Leaf $File
    if ($status -eq "Valid") {
        # the certificate lasts three days: only the timestamp keeps the signature good after that
        if (-not $signature.TimeStamperCertificate) { throw "$leaf is signed but has no timestamp, so its signature would soon expire" }
        Write-Host "Signature checked: $leaf is signed by $($signature.SignerCertificate.GetNameInfo('SimpleName', $false)) and timestamped"
    } elseif ($status -eq "NotSigned" -and $AllowUnsigned) {
        $script:Unsigned += $leaf
        Write-Host "RELEASE IS UNSIGNED: $leaf has no signature (-AllowUnsigned)" -ForegroundColor Yellow
    } else {
        throw ("$leaf isn't properly signed (its signature status is $status), so this can't be a release. " +
               "Set up signing (see scripts\sign_windows.ps1), or add -AllowUnsigned to ship it unsigned on purpose.")
    }
}

$iscc = Find-Iscc $Iscc
$sign = Join-Path $PSScriptRoot "sign_windows.ps1"
Assert-LockCurrent

# 1. the build venv, from the hash-locked requirements
if ($Release -and (Test-Path -LiteralPath $Venv)) {
    Write-Host "A release starts from a new build venv: removing $Venv"
    Remove-Item -LiteralPath $Venv -Recurse -Force
}
$venvPython = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "Making the build venv in $Venv"
    Invoke-Native $Python @("-m", "venv", $Venv)
}
Invoke-Native $venvPython @("-m", "pip", "install", "--disable-pip-version-check", "--quiet",
    "--require-hashes", "-r", $Lock)

$names = @{}
foreach ($line in (& $venvPython (Join-Path $Packaging "names.py"))) {
    $key, $value = $line -split "=", 2
    $names[$key] = $value
}
if ($LASTEXITCODE -ne 0 -or -not $names["AppVersion"]) { throw "Couldn't read the app's names and version" }
$kind = if (-not $Release) { "(not a release)" } elseif ($AllowUnsigned) { "release, unsigned allowed" } else { "release" }
Write-Host "Building $($names['AppName']) $($names['AppVersion']) $kind"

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

$caFile = Join-Path $internal "certifi\cacert.pem"
if (-not (Test-Path -LiteralPath $caFile)) { throw "The app folder has no certifi\cacert.pem, so the update check couldn't check GitHub's certificate" }
Write-Host "Certificate list in the app: certifi\cacert.pem"

Test-Smoke $exe

# 3. sign the exe before it goes into the zip and the installer
Invoke-Sign $exe

# 4. the zip
$zip = Join-Path $Dist "SnipJack-windows.zip"
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($appDir, $zip, [System.IO.Compression.CompressionLevel]::Optimal, $true)

# 5. the installer
$isccArgs = @("/Q", "/O$Dist")
foreach ($key in @("AppName", "AppVersion", "AppNumVersion", "AppExe", "AppUserModelId", "RunValueName", "AppMutex",
                   "DataFolder", "OldAppName")) {
    $isccArgs += "/D$key=$($names[$key])"
}
$isccArgs += "/DSourceDir=$appDir"
$icon = Join-Path $Build "pyinstaller\snipper\icon\snipper.ico"  # the spec draws it there (workpath\icon)
if (-not (Test-Path -LiteralPath $icon)) { throw "The spec made no icon at $icon" }
$isccArgs += "/DIconFile=$icon"
# Setup and the uninstaller inside it are signed exactly when the app was. $q and $f are Inno's: a
# quote, and the file to sign.
$innoSigns = (Get-AuthenticodeSignature -LiteralPath $exe).Status -eq "Valid"
if ($innoSigns) {
    $isccArgs += "/DSigned"
    $isccArgs += '/Ssnipjack=$q' + (Get-Process -Id $PID).Path + '$q -NoProfile -File $q' + $sign + '$q -Files $f'
}
$isccArgs += (Join-Path $Packaging "installer.iss")
Invoke-Native $iscc $isccArgs
$setup = Join-Path $Dist "SnipJack-Setup.exe"
if (-not (Test-Path -LiteralPath $setup)) { throw "Inno Setup made no $setup" }
if ($innoSigns) { Assert-Signed $setup } else { Invoke-Sign $setup }

# 6. checksums
$sums = foreach ($file in @($exe, $zip, $setup)) {
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLower()
    "$hash  $(Split-Path -Leaf $file)"
}
Set-Content -LiteralPath (Join-Path $Dist "SHA256SUMS-windows.txt") -Value $sums -Encoding ascii
foreach ($line in $sums) { Write-Host "SHA-256 $line" }

if ($script:Unsigned.Count -gt 0) {
    Write-Host ""
    Write-Host "RELEASE IS UNSIGNED: $($script:Unsigned -join ' and ') carry no signature, so Windows will warn whoever runs them." -ForegroundColor Yellow
}
