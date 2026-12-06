; Inno Setup 6 script for the SnipJack installer.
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
AppPublisherURL=https://github.com/jackneil/snipjack
AppSupportURL=https://github.com/jackneil/snipjack/issues
AppUpdatesURL=https://github.com/jackneil/snipjack/releases
AppCopyright=Copyright (c) 2026 Jack Neil
VersionInfoVersion={#AppNumVersion}
VersionInfoCompany=Jack Neil
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
; for this user only, so it never asks for an administrator
PrivilegesRequired=lowest
; the folder the copy already installed is in, unless that's the default folder of the app's
; name before 1.1.0 (Jacked Magic Snipper): then the default folder of the new name (InstallDir)
DefaultDirName={code:InstallDir}
UsePreviousAppDir=no
DisableProgramGroupPage=yes
DisableDirPage=auto
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile={#IconFile}
OutputBaseFilename=SnipJack-Setup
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
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{427ACE25-0200-484C-8570-202660086BDC}_is1';
  // the app's name before 1.1.0: its folder, exe, sign-in entry and shortcuts
  OldAppName = 'Jacked Magic Snipper';

var
  OldDir: String;         // the folder of a copy installed under the old name, or ''
  OldAutostart: Boolean;  // that copy started when its user signed in

// Stop every process started from exactly this exe file. A copy run from anywhere else is
// left alone.
procedure StopExe(Exe: String);
var
  Script: String;
  Code: Integer;
begin
  StringChangeEx(Exe, '''', '''''', True);
  Script := '$p = @(Get-Process | Where-Object { $_.Path -eq ''' + Exe + ''' }); ' +
            'if ($p.Count) { $p | Stop-Process -Force; $p | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue }';
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
       '-NoProfile -NonInteractive -Command "' + Script + '"',
       '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// The folder of the copy already installed, '' on a first install.
function PreviousDir(): String;
begin
  if not RegQueryStringValue(HKCU, UninstallKey, 'Inno Setup: App Path', Result) then
    Result := '';
  Result := RemoveBackslash(Result);
end;

function InitializeSetup(): Boolean;
begin
  OldDir := PreviousDir();
  if CompareText(ExtractFileName(OldDir), OldAppName) <> 0 then
    OldDir := '';
  Result := True;
end;

function InstallDir(Param: String): String;
begin
  Result := PreviousDir();
  if (Result = '') or (OldDir <> '') then
    Result := ExpandConstant('{localappdata}\Programs\{#AppName}');
end;

// An upgrade from the old name: close that copy and take its sign-in entry, remembering whether
// there was one, so the new copy gets one in its place.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Command: String;
begin
  Result := '';
  if OldDir = '' then
    exit;
  StopExe(OldDir + '\' + OldAppName + '.exe');
  if RegQueryStringValue(HKCU, RunKey, OldAppName, Command) then
    if Pos(Lowercase(OldDir + '\'), Lowercase(Command)) > 0 then
    begin
      OldAutostart := True;
      RegDeleteValue(HKCU, RunKey, OldAppName);
    end;
end;

// ...then, once the new copy is in, delete the old folder and shortcuts.
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep <> ssPostInstall) or (OldDir = '') then
    exit;
  if OldAutostart then
    RegWriteStringValue(HKCU, RunKey, '{#RunValueName}', '"' + ExpandConstant('{app}\{#AppExe}') + '" --hidden');
  if CompareText(OldDir, RemoveBackslash(ExpandConstant('{app}'))) <> 0 then
    DelTree(OldDir, True, True, True);
  DeleteFile(ExpandConstant('{autoprograms}\') + OldAppName + '.lnk');
  DeleteFile(ExpandConstant('{autodesktop}\') + OldAppName + '.lnk');
end;

// Windows won't delete a running exe, and the uninstaller (unlike Setup) doesn't use the
// Restart Manager, so close any copy started from this folder first.
function InitializeUninstall(): Boolean;
begin
  Result := True;
  StopExe(ExpandConstant('{app}\{#AppExe}'));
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
