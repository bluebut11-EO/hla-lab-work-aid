; Inno Setup script. Build: iscc /DAppVersion=1.0.0 installer\setup.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E0E6C7B-5C0B-4F0C-9B0E-3B7A1C5D2F41}
AppName=HLA Lab Work Aid
AppVersion={#AppVersion}
AppPublisher=bluebut11-EO
AppPublisherURL=https://github.com/bluebut11-EO/hla-lab-work-aid
DefaultDirName={autopf}\HLA Lab Work Aid
DefaultGroupName=HLA Lab Work Aid
DisableProgramGroupPage=yes
; No administrator rights needed; an administrator can still install for everyone
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=HLA-Lab-Work-Aid-Setup-{#AppVersion}
SetupIconFile=..\hlalab\assets\icon.ico
UninstallDisplayIcon={app}\HLALabWorkAid.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
#if FileExists(CompilerPath + "Languages\Korean.isl")
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
#endif

[CustomMessages]
en.FolderTitle=Choose data folders
en.FolderSub=Where should HLA Lab Work Aid keep its files?
en.FolderText=Choose the same shared folder on every computer. You can change both later in Settings.
en.LocalDir=Local folder for reports, labels and exports on this computer:
en.SharedDir=Shared folder for the common database (for example a folder on your shared drive):
en.DemoIcon=HLA Lab Work Aid (demo)
#if FileExists(CompilerPath + "Languages\Korean.isl")
ko.FolderTitle=데이터 폴더 선택
ko.FolderSub=HLA Lab Work Aid 파일을 어디에 둘까요?
ko.FolderText=모든 PC에서 같은 공유 폴더를 선택하세요. 나중에 설정에서 바꿀 수 있습니다.
ko.LocalDir=이 PC의 기본 파일 폴더 (보고서, 라벨, 내보낸 파일):
ko.SharedDir=공유 폴더 (여러 PC가 함께 쓰는 데이터베이스, 예: 공유 드라이브의 폴더):
ko.DemoIcon=HLA Lab Work Aid (데모)
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[Files]
Source: "..\dist\HLALabWorkAid\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Old library files must not mix with new ones after an update
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\HLA Lab Work Aid"; Filename: "{app}\HLALabWorkAid.exe"
Name: "{group}\{cm:DemoIcon}"; Filename: "{app}\HLALabWorkAid.exe"; Parameters: "--demo"
Name: "{autodesktop}\HLA Lab Work Aid"; Filename: "{app}\HLALabWorkAid.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\HLALabWorkAid.exe"; Description: "{cm:LaunchProgram,HLA Lab Work Aid}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Only the program. Databases, reports and settings are never removed.
Type: files; Name: "{app}\install_defaults.txt"

[Code]
var
  Folders: TInputDirWizardPage;

procedure InitializeWizard;
begin
  Folders := CreateInputDirPage(wpSelectDir, CustomMessage('FolderTitle'), CustomMessage('FolderSub'),
    CustomMessage('FolderText'), False, '');
  Folders.Add(CustomMessage('LocalDir'));
  Folders.Add(CustomMessage('SharedDir'));
  { Silent installs can pass /LOCALDIR= and /SHAREDDIR= }
  Folders.Values[0] := ExpandConstant('{param:LOCALDIR|' + GetPreviousData('LocalDir', ExpandConstant('{userdocs}\HLA Lab Work Aid')) + '}');
  Folders.Values[1] := ExpandConstant('{param:SHAREDDIR|' + GetPreviousData('SharedDir', ExpandConstant('{userdocs}\HLA Lab Work Aid\Shared')) + '}');
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'LocalDir', Folders.Values[0]);
  SetPreviousData(PreviousDataKey, 'SharedDir', Folders.Values[1]);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    SaveStringToFile(ExpandConstant('{app}\install_defaults.txt'),
      Utf8Encode('local_dir=' + Folders.Values[0] + #13#10 + 'shared_dir=' + Folders.Values[1] + #13#10), False);
end;
