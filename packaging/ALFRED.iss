#ifndef BundleDir
  #define BundleDir "..\dist\ALFRED"
#endif
#ifndef ReleaseDir
  #define ReleaseDir "..\release"
#endif

[Setup]
AppId={{D4BFC620-610B-4AF7-81BF-215ECAC7297B}
AppName=ALFRED
AppVersion=1.1.0
AppPublisher=Life on our Trails
AppPublisherURL=https://sourabh48.github.io/alfred_ai/
AppSupportURL=https://github.com/sourabh48/alfred_ai/issues
AppCopyright=Copyright (c) 2026 Life on our Trails
DefaultDirName={localappdata}\Programs\ALFRED
DefaultGroupName=ALFRED
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#ReleaseDir}
OutputBaseFilename=ALFRED-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\static\alfred.ico
UninstallDisplayIcon={app}\ALFRED Launcher.exe
UninstallDisplayName=ALFRED
CloseApplications=no
#ifdef AlfredReleaseSigned
; scripts/package_windows_release.py defines alfredsign with ISCC /S. Without it, the compile fails.
SignTool=alfredsign
; Also covers Setup's temporary self-copies, per the Inno Setup SignedUninstaller documentation.
SignedUninstaller=yes
; The callback retries transient timestamp failures itself.
SignToolRetryCount=0
#else
AppVerName=ALFRED {#SetupSetting("AppVersion")} (UNSIGNED DEVELOPMENT BUILD)
VersionInfoDescription=ALFRED Setup - UNSIGNED DEVELOPMENT BUILD
#endif

[InstallDelete]
; An update replaces the program files completely: a migration or module dropped from this version must not stay and load.
; Personal data is never here; it is in the separate data folder.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
#ifdef AlfredReleaseSigned
; The pipeline signs these before embedding; signcheck stops an unsigned copy being stored.
Source: "{#BundleDir}\ALFRED.exe"; DestDir: "{app}"; Flags: ignoreversion signcheck
Source: "{#BundleDir}\ALFRED Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion signcheck
Source: "{#BundleDir}\*"; Excludes: "\ALFRED.exe,\ALFRED Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#else
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif
Source: "windows\Uninstall ALFRED.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\ALFRED"; Filename: "{app}\ALFRED Launcher.exe"; WorkingDir: "{app}"
Name: "{group}\Stop ALFRED"; Filename: "{app}\ALFRED Launcher.exe"; Parameters: "stop"; WorkingDir: "{app}"
Name: "{group}\Uninstall ALFRED"; Filename: "{uninstallexe}"; WorkingDir: "{app}"
Name: "{autodesktop}\ALFRED"; Filename: "{app}\ALFRED Launcher.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\ALFRED Launcher.exe"; Description: "Open ALFRED"; Flags: nowait postinstall skipifsilent

[Messages]
ConfirmUninstall=Remove %1 from this computer? Your saved accounts, documents and settings will be kept.
UninstalledAll=ALFRED was removed. Your saved accounts, documents and settings are still in your data folder.

[Code]
const
  StillRunning = 'ALFRED is still running or finishing its work. Right-click its icon near the clock, choose "Stop ALFRED", wait a minute and try again. Nothing was removed.';

function IsRunning(FileName: String): Boolean;
var Stream: TFileStream;
begin
  { Windows lets nobody open a program for writing while it runs, whichever data folder it uses. }
  Result := False;
  if FileExists(ExpandConstant('{app}\') + FileName) then
    try
      Stream := TFileStream.Create(ExpandConstant('{app}\') + FileName, fmOpenReadWrite or fmShareExclusive);
      Stream.Free;
    except
      Result := True;
    end;
end;

function StopAlfred: Boolean;
var ExitCode, Attempt: Integer;
begin
  { "stop" reaches only the normal data folder, and cannot run at all after a half-finished update. So its answer does not
    decide: what is still running from this folder does. }
  if FileExists(ExpandConstant('{app}\ALFRED.exe')) then
    Exec(ExpandConstant('{app}\ALFRED.exe'), 'stop', '', SW_HIDE, ewWaitUntilTerminated, ExitCode);
  for Attempt := 1 to 20 do begin
    Result := not (IsRunning('ALFRED.exe') or IsRunning('ALFRED Launcher.exe') or
      IsRunning('_internal\alfred-link.exe'));
    if Result then
      Break;
    Sleep(500);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not StopAlfred then
    Result := StillRunning;
end;

function ContainsExecutable(Command, FileName: String): Boolean;
var FullPath, EscapedPath: String;
begin
  FullPath := ExpandConstant('{app}\') + FileName;
  EscapedPath := FullPath;
  StringChangeEx(EscapedPath, #39, #39 + #39, True);
  Result := (Pos(Lowercase(#34 + FullPath + #34), Lowercase(Command)) > 0) or
    (Pos(Lowercase(#39 + EscapedPath + #39), Lowercase(Command)) > 0);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var StartupCommand: String;
begin
  if CurUninstallStep = usUninstall then begin
    { This runs after confirmation, before any application files are removed. }
    if not StopAlfred then begin
      SuppressibleMsgBox(StillRunning, mbError, MB_OK, IDOK);
      Abort;
    end;
  end;
  if CurUninstallStep = usPostUninstall then begin
    if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run',
      'ALFRED', StartupCommand) then
      if ContainsExecutable(StartupCommand, 'ALFRED.exe') or
        ContainsExecutable(StartupCommand, 'ALFRED Launcher.exe') then
        RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ALFRED');
  end;
end;
