#ifndef AppVersion
  #define AppVersion "1.7.0"
#endif

[Setup]
AppId={{C6E42D19-83A1-4F92-92D7-48F08B7C2D11}
AppName=A.T.E.L.I.E.R.
AppVersion={#AppVersion}
AppVerName=A.T.E.L.I.E.R. {#AppVersion}
AppPublisher=Atelier of Inquiry
AppPublisherURL=https://sebasnyc.github.io/atelier-of-inquiry/
AppSupportURL=https://github.com/sebasnyc/atelier-of-inquiry/releases
AppUpdatesURL=https://github.com/sebasnyc/atelier-of-inquiry/releases
DefaultDirName={localappdata}\Programs\ATELIER
DefaultGroupName=A.T.E.L.I.E.R.
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=output
OutputBaseFilename=ATELIER-{#AppVersion}-Windows-x64-Setup
SetupIconFile=..\static\art\atelier_icon.ico
UninstallDisplayIcon={app}\ATELIER.exe
LicenseFile=..\LICENSE.md
InfoBeforeFile=INSTALLER_NOTICE.txt
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
Uninstallable=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "autostart"; Description: "Start companion quietly in system tray at &Windows sign-in"; GroupDescription: "Background updates:"; Flags: unchecked

[Files]
Source: "..\dist\ATELIER\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\A.T.E.L.I.E.R.\A.T.E.L.I.E.R."; Filename: "{app}\ATELIER.exe"; AppUserModelID: "AtelierOfInquiry.Atelier.Desktop"
Name: "{autoprograms}\A.T.E.L.I.E.R.\A.T.E.L.I.E.R. (Research Library)"; Filename: "{app}\ATELIER.exe"; Parameters: "--hash #archive"; AppUserModelID: "AtelierOfInquiry.Atelier.Desktop"
Name: "{autoprograms}\A.T.E.L.I.E.R.\A.T.E.L.I.E.R. (Safe Offline Mode)"; Filename: "{app}\ATELIER.exe"; Parameters: "--safe-mode"; AppUserModelID: "AtelierOfInquiry.Atelier.Desktop"
Name: "{autodesktop}\A.T.E.L.I.E.R."; Filename: "{app}\ATELIER.exe"; Tasks: desktopicon; AppUserModelID: "AtelierOfInquiry.Atelier.Desktop"

[Run]
Filename: "{app}\ATELIER.exe"; Description: "Launch A.T.E.L.I.E.R. Desktop Companion"; Flags: nowait postinstall skipifsilent
Filename: "{app}\ATELIER.exe"; Flags: nowait; Check: IsAtelierUpdate

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ATELIER"; ValueData: """{app}\ATELIER.exe"" --hash #companion"; Tasks: autostart; Flags: uninsdeletevalue

[Code]
function IsAtelierUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:ATELIERUPDATE|0}') = '1';
end;
