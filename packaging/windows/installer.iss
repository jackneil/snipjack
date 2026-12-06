; Inno Setup 6 script for the Jacked Magic Snipper installer.
;
; Build it with scripts\build_windows.ps1. That script passes the names below with /D, taken
; from the app itself (packaging\windows\names.py), so the Run value, the mutex and the data
; folder here are always the ones the app uses.

#ifndef AppName
  #error Build with scripts\build_windows.ps1: it defines AppName, AppVersion and the rest
#endif

[Setup]
; one AppId for good: it is how an upgrade finds the copy already installed
AppId={{427ACE25-0200-484C-8570-202660086BDC}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Jack Neil
AppPublisherURL=https://github.com/jackneil/jacked-magic-snipper
AppSupportURL=https://github.com/jackneil/jacked-magic-snipper/issues
AppUpdatesURL=https://github.com/jackneil/jacked-magic-snipper/releases
AppCopyright=Copyright (c) 2026 Jack Neil
VersionInfoVersion={#AppNumVersion}
VersionInfoCompany=Jack Neil
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
; for this user only, so it never asks for an administrator
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile={#IconFile}
OutputBaseFilename=JackedMagicSnipper-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; an upgrade closes a running copy first: Windows' Restart Manager finds whatever holds the
; files being replaced (the exe and its _internal folder), so nothing else is ever touched
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no
; an upgrade starts with every task unticked, so it never turns "Start when I sign in" back on
; after someone turned it off in the app's own Settings
UsePreviousTasks=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startup"; Description: "Start when I sign in"; GroupDescription: "Starting:"; Flags: unchecked

[InstallDelete]
; an upgrade replaces the whole bundled runtime, so no file from an older version lingers
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelId}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelId}"; Tasks: desktopicon

[Registry]
; the same value the app's own "Start when I sign in" box writes, so the two always agree
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#RunValueName}"; ValueData: """{app}\{#AppExe}"" --hidden"; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

// Windows won't delete a running exe, and the uninstaller (unlike Setup) doesn't use the
// Restart Manager, so close any copy started from this folder first. Only processes whose
// file is this exe are touched; a copy run from anywhere else is left alone.
function InitializeUninstall(): Boolean;
var
  Exe, Script: String;
  Code: Integer;
begin
  Result := True;
  Exe := ExpandConstant('{app}\{#AppExe}');
  StringChangeEx(Exe, '''', '''''', True);
  Script := '$p = @(Get-Process | Where-Object { $_.Path -eq ''' + Exe + ''' }); ' +
            'if ($p.Count) { $p | Stop-Process -Force; $p | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue }';
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
       '-NoProfile -NonInteractive -Command "' + Script + '"',
       '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// Take away the sign-in entry when it starts this copy, whether the installer or the app's
// own Settings box wrote it. An entry pointing at some other copy is left alone.
procedure RemoveRunValue();
var
  Command: String;
begin
  if RegQueryStringValue(HKCU, RunKey, '{#RunValueName}', Command) then
    if Pos(Lowercase(ExpandConstant('{app}\{#AppExe}')), Lowercase(Command)) > 0 then
      RegDeleteValue(HKCU, RunKey, '{#RunValueName}');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usUninstall then
    RemoveRunValue();
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{userappdata}\{#DataFolder}');
    // settings and the clip history live here: ask, and keep them unless the answer is yes
    // (a silent uninstall keeps them)
    if DirExists(DataDir) then
      if SuppressibleMsgBox('Also delete your settings and clip history?' + #13#10#13#10 +
          'They are in ' + DataDir + #13#10#13#10 +
          'Choose No to keep them for the next time you install it.',
          mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
