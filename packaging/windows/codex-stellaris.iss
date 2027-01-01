#ifndef MyAppVersion
  #define MyAppVersion "0.1.0-beta.10"
#endif

#ifndef MyAppSetupVersion
  #define MyAppSetupVersion "0.1.0.2007"
#endif

#ifndef MySourceDir
  #define MySourceDir "..\..\dist\codex-stellaris"
#endif

#ifndef MyOutputDir
  #define MyOutputDir "..\..\dist\installer"
#endif

[Setup]
AppId={{40AA1AD5-B014-47A1-BA35-60CD614A408A}
AppName=Codex: Stellaris
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppSetupVersion}
AppPublisher=Codex: Stellaris
AppPublisherURL=https://github.com/ozzifan/codex-stellaris
DefaultDirName={localappdata}\Programs\Codex Stellaris
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#MyOutputDir}
OutputBaseFilename=Codex-Stellaris-{#MyAppVersion}-Setup
SetupIconFile=codex.ico
UninstallDisplayIcon={app}\Codex Stellaris.exe
AppMutex=Local\CodexStellarisTrayMutex
CloseApplications=yes
ChangesEnvironment=yes
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
Name: "addtopath"; Description: "Add codex-stellaris CLI to your user PATH"; GroupDescription: "Command line:"; Flags: unchecked

[Files]
Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Codex Stellaris"; Filename: "{app}\Codex Stellaris.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Codex Stellaris"; Filename: "{app}\Codex Stellaris.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\Codex Stellaris.exe"; WorkingDir: "{app}"; Description: "Launch Codex: Stellaris"; Flags: nowait postinstall skipifsilent

[Code]
function StripTrailingBackslashes(const S: string): string;
begin
  Result := S;
  while (Length(Result) > 1) and (Result[Length(Result)] = '\') do
    Delete(Result, Length(Result), 1);
end;

function PathEntryEquals(const A, B: string): Boolean;
begin
  Result := CompareText(StripTrailingBackslashes(Trim(A)), StripTrailingBackslashes(Trim(B))) = 0;
end;

procedure AddDirToUserPath(const Dir: string);
var
  CurrentPath: string;
  Remaining: string;
  Entry: string;
  SepPos: Integer;
  NewPath: string;
begin
  CurrentPath := '';
  RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', CurrentPath);

  Remaining := CurrentPath;
  while Remaining <> '' do
  begin
    SepPos := Pos(';', Remaining);
    if SepPos > 0 then
    begin
      Entry := Copy(Remaining, 1, SepPos - 1);
      Delete(Remaining, 1, SepPos);
    end
    else
    begin
      Entry := Remaining;
      Remaining := '';
    end;

    if (Trim(Entry) <> '') and PathEntryEquals(Entry, Dir) then
      Exit;
  end;

  if CurrentPath = '' then
    NewPath := Dir
  else if CurrentPath[Length(CurrentPath)] = ';' then
    NewPath := CurrentPath + Dir
  else
    NewPath := CurrentPath + ';' + Dir;

  RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', NewPath);
end;

procedure RemoveDirFromUserPath(const Dir: string);
var
  CurrentPath: string;
  Remaining: string;
  Entry: string;
  SepPos: Integer;
  NewPath: string;
  Found: Boolean;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', CurrentPath) then
    Exit;

  Remaining := CurrentPath;
  NewPath := '';
  Found := False;
  while Remaining <> '' do
  begin
    SepPos := Pos(';', Remaining);
    if SepPos > 0 then
    begin
      Entry := Copy(Remaining, 1, SepPos - 1);
      Delete(Remaining, 1, SepPos);
    end
    else
    begin
      Entry := Remaining;
      Remaining := '';
    end;

    if (Trim(Entry) <> '') and PathEntryEquals(Entry, Dir) then
      Found := True
    else if Entry <> '' then
    begin
      if NewPath <> '' then
        NewPath := NewPath + ';';
      NewPath := NewPath + Entry;
    end;
  end;

  if Found then
    RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', NewPath);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddDirToUserPath(ExpandConstant('{app}'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveDirFromUserPath(ExpandConstant('{app}'));
end;
