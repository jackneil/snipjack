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
; an upgrade goes into the folder the copy already installed is in, whatever its name (a copy
; from before 1.1.0, Jacked Magic Snipper, keeps its folder: see the [Code] below)
DefaultDirName={localappdata}\Programs\{#AppName}
; a log of every install in the user's temp folder (Setup Log yyyy-mm-dd #nnn.txt), with the
; [Code] steps in it, so an upgrade that half-worked on someone's PC can be traced
SetupLogging=yes
DisableProgramGroupPage=yes
DisableDirPage=auto
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile={#IconFile}
OutputBaseFilename=SnipJack-Setup
; Inno signs Setup, the uninstaller and the temporary copies Setup runs, and stops if any of them
; ends up without a signature. The build script defines Signed, and this tool, when it signed the app.
#ifdef Signed
SignTool=snipjack
SignedUninstaller=yes
SignToolRetryDelay=5000
#endif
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
; (an update the app installs itself is silent, so this is skipped: DeinitializeSetup starts it)
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

var
  OldExe: String;         // the exe of a copy from before 1.1.0 in this folder, or ''
  OldAutostart: Boolean;  // that copy started when its user signed in

// True when the app ran this Setup to update itself (it passes /UPDATE=1).
function IsAppUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

// An update the app started ends by starting the app again, whether the install went through
// or Setup gave up partway (it doesn't put back files it already replaced), so the app never
// just disappears without a try. It starts hidden, the way sign-in starts it: the copy that
// starts says which happened in a note by its tray icon (it compares its version with the one it
// was installing), and the window stays shut until it's opened.
procedure DeinitializeSetup();
var
  Exe: String;
  Code: Integer;
begin
  if not IsAppUpdate() then
    exit;
  try
    Exe := ExpandConstant('{app}\{#AppExe}');
  except
    Log('an update: no install folder to start the app from');
    exit;
  end;
  if not FileExists(Exe) then
    Log('an update: ' + Exe + ' is not there to start')
  else if Exec(Exe, '--hidden', ExtractFilePath(Exe), SW_SHOWNORMAL, ewNoWait, Code) then
    Log('an update: started ' + Exe)
  else
    Log('an update: could not start ' + Exe + ' (' + SysErrorMessage(Code) + ')');
end;

// Stop every process started from exactly this exe file, and say whether none is left. A copy
// run from anywhere else is left alone.
function StopExe(Exe: String): Boolean;
var
  Quoted, Script: String;
  Code: Integer;
begin
  Quoted := Exe;
  StringChangeEx(Quoted, '''', '''''', True);
  Script := '$p = @(Get-Process | Where-Object { $_.Path -eq ''' + Quoted + ''' }); ' +
            'if ($p.Count) { $p | Stop-Process -Force; $p | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue }; ' +
            'if (@(Get-Process | Where-Object { $_.Path -eq ''' + Quoted + ''' }).Count) { exit 1 }';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
              '-NoProfile -NonInteractive -Command "' + Script + '"',
              '', SW_HIDE, ewWaitUntilTerminated, Code) then
  begin
    Log('StopExe: PowerShell did not run (' + SysErrorMessage(Code) + ') for ' + Exe);
    Result := True;  // the Restart Manager still closes a copy whose files are replaced
    exit;
  end;
  Result := Code = 0;
  Log(Format('StopExe: %s, exit %d', [Exe, Code]));
end;

// An upgrade of a copy from before 1.1.0 (named {#OldAppName}) happens in its own folder: close
// it, and remember whether it started at sign-in, so the new copy gets that entry in its place.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Command: String;
begin
  Result := '';
  OldExe := ExpandConstant('{app}\{#OldAppName}.exe');
  if not FileExists(OldExe) then
  begin
    OldExe := '';
    exit;
  end;
  Log('upgrading a copy from before 1.1.0: ' + OldExe);
  if not StopExe(OldExe) then
  begin
    Result := '{#OldAppName} is still running. Quit it (right-click its tray icon, Quit), then run Setup again.';
    exit;
  end;
  OldAutostart := RegQueryStringValue(HKCU, RunKey, '{#OldAppName}', Command)
    and (Pos(Lowercase(OldExe), Lowercase(Command)) > 0);
  Log(Format('the old copy starts at sign-in: %d', [Ord(OldAutostart)]));
end;

// ...then, once the new copy is in, take away the old exe, its shortcuts and its sign-in entry.
// Nothing else in the folder is touched.
// (Inno reads any line that starts with "[" as a new section, even here, so no line below may.)
procedure CurStepChanged(CurStep: TSetupStep);
var
  Moved: Boolean;
begin
  if (CurStep <> ssPostInstall) or (OldExe = '') then
    exit;
  Log(Format('deleted the old exe: %d', [Ord(DeleteFile(OldExe))]));
  Log(Format('deleted the old Start menu entry: %d', [Ord(DeleteFile(ExpandConstant('{autoprograms}\{#OldAppName}.lnk')))]));
  DeleteFile(ExpandConstant('{autodesktop}\{#OldAppName}.lnk'));
  if OldAutostart then
  begin
    RegDeleteValue(HKCU, RunKey, '{#OldAppName}');
    Moved := RegWriteStringValue(HKCU, RunKey, '{#RunValueName}', '"' + ExpandConstant('{app}\{#AppExe}') + '" --hidden');
    Log(Format('moved the sign-in entry: %d', [Ord(Moved)]));
  end;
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
