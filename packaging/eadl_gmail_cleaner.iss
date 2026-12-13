; Inno Setup script for the Windows folder build.
; Install Inno Setup, build with packaging\build_windows.ps1, then compile this script.

#define AppName "EADL Gmail Cleaner"
#define AppVersion "2.1.0"
#define AppPublisher "Embedded AI Design Labs Pvt Ltd"
#define AppURL "https://www.embedailabs.com"

[Setup]
AppId={{8F3C2A91-6B14-4D0E-9A77-2C5E1B0D4F18}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
DefaultDirName={autopf}\EADL\Gmail Cleaner
DefaultGroupName=EADL
OutputBaseFilename=EADL-Gmail-Cleaner-2.1.0-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\EADL Gmail Cleaner.exe
SetupIconFile=..\assets\eadl.ico

[Files]
Source: "..\dist\EADL Gmail Cleaner\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\EADL Gmail Cleaner"; Filename: "{app}\EADL Gmail Cleaner.exe"
Name: "{autodesktop}\EADL Gmail Cleaner"; Filename: "{app}\EADL Gmail Cleaner.exe"

[Run]
Filename: "{app}\EADL Gmail Cleaner.exe"; Description: "Open EADL AI Gmail Cleaner"; Flags: nowait postinstall skipifsilent
