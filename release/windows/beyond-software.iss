; Beyond Software for Windows: Inno Setup 6 script. Built on Windows by .github/workflows/release.yml:
;   python -m release.build --platform windows-x64          (dist\windows\hub\<version>\: the hub payload)
;   windres release\windows\launcher.rc -O coff -o dist\windows\launcher.res      (the icon)
;   gcc -O2 -municode -mwindows -o "dist\windows\Beyond Software.exe" release\launcher.c dist\windows\launcher.res
;   iscc /DAppVersion=<version> release\windows\beyond-software.iss   ->  dist\Beyond Software Setup.exe
;
; Per user, without administrator rights, into %LOCALAPPDATA%\Programs\Beyond Software (the folder the hub uses for
; itself and its products). Removing it first removes the installed products, asking whether their data goes too.

#ifndef AppVersion
  #error Pass the version: iscc /DAppVersion=0.1.0 beyond-software.iss
#endif

[Setup]
AppId={{6B1D4C7A-3E2F-4F0B-9A55-0C8E2D7B1F40}
AppName=Beyond Software
AppVersion={#AppVersion}
AppVerName=Beyond Software {#AppVersion}
AppPublisher=Beyondia
DefaultDirName={localappdata}\Programs\Beyond Software
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist
OutputBaseFilename=Beyond Software Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\icon\beyond-software.ico
UninstallDisplayName=Beyond Software
UninstallDisplayIcon={app}\Beyond Software.exe
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop icon"; Flags: unchecked

[Files]
Source: "..\..\dist\windows\Beyond Software.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\dist\windows\hub\{#AppVersion}\*"; DestDir: "{app}\hub\{#AppVersion}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Beyond Software"; Filename: "{app}\Beyond Software.exe"; AppUserModelID: "Beyondia.BeyondSoftware"
Name: "{userdesktop}\Beyond Software"; Filename: "{app}\Beyond Software.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Beyond Software.exe"; Description: "Open Beyond Software"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; What the hub made after installing: its later versions, the products' program files, downloads and its own state.
; The products' data folders (%LOCALAPPDATA%\<product>) are not here: they go only if the user says so below.
Type: filesandordirs; Name: "{app}\hub"
Type: filesandordirs; Name: "{app}\products"
Type: filesandordirs; Name: "{app}\downloads"
Type: filesandordirs; Name: "{app}\logs"
Type: files; Name: "{app}\state.json"
Type: files; Name: "{app}\ui.json"
Type: files; Name: "{app}\hub.lock"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
begin
  { The launcher starts the version named here; a self-update later replaces this file. }
  if CurStep = ssPostInstall then
    SaveStringToFile(ExpandConstant('{app}\hub\current.txt'), '{#AppVersion}' + #13#10, False);
end;

function InitializeUninstall(): Boolean;
var
  Version: AnsiString;
  Python, Params: String;
  Answer, Code: Integer;
begin
  Result := True;
  if not LoadStringFromFile(ExpandConstant('{app}\hub\current.txt'), Version) then
    exit;
  Python := ExpandConstant('{app}\hub\') + Trim(String(Version)) + '\python\python.exe';
  if not FileExists(Python) then
    exit;
  Params := '-I -B -m beyond_software uninstall-all';
  if not UninstallSilent then
  begin
    Answer := MsgBox('Beyond Software will first remove the Beyond products you installed.' + #13#10 + #13#10 +
                     'Also delete their data (databases, settings, backups)?' + #13#10 +
                     'Choose No to keep the data on this computer.', mbConfirmation, MB_YESNOCANCEL);
    if Answer = IDCANCEL then
    begin
      Result := False;
      exit;
    end;
    if Answer = IDYES then
      Params := Params + ' --delete-data';
  end;
  if (not Exec(Python, Params, '', SW_HIDE, ewWaitUntilTerminated, Code)) or (Code <> 0) then
    if not UninstallSilent then
      if MsgBox('Some products could not be removed cleanly. Remove Beyond Software anyway?', mbError, MB_YESNO) = IDNO then
        Result := False;
end;
