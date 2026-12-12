# One command for this machine: Python, libraries, Inno Setup, and the installer.
# End users run dist\EADL-Gmail-Cleaner-2.0.0-Setup.exe and do not run this script.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Refresh-Path {
    $machine = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Ensure-Command($Name, $WingetId) {
    if (Get-Command $Name -ErrorAction SilentlyContinue) {
        return
    }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is required to install $WingetId."
    }
    winget install --id $WingetId --exact --accept-package-agreements --accept-source-agreements --disable-interactivity
    Refresh-Path
}

Ensure-Command python Python.Python.3.12

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    python -m venv .venv
}
& $Python -m pip install --upgrade pip
& $Python -m pip install -r (Join-Path $Root "requirements.txt") pyinstaller

$Iscc = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $Iscc)) {
    $Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
}
if (-not (Test-Path $Iscc)) {
    winget install --id JRSoftware.InnoSetup --exact --accept-package-agreements --accept-source-agreements --disable-interactivity
    $Iscc = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"
}
if (-not (Test-Path $Iscc)) {
    throw "Inno Setup installed, but ISCC.exe was not found. The preprocessor plugin ships with Inno Setup 6."
}

& $Python (Join-Path $Root "packaging\make_icon.py")
& $Python -m PyInstaller --noconfirm (Join-Path $Root "packaging\eadl_gmail_cleaner.spec")
& $Iscc "/O$Root\dist" (Join-Path $Root "packaging\eadl_gmail_cleaner.iss")
Write-Host "Installer ready: $Root\dist\EADL-Gmail-Cleaner-2.0.0-Setup.exe"
