; Inno Setup script: Metascrub Windows installer (GUI + CLI).
; Build:  iscc /DAppVersion=0.3.0 packaging\metascrub.iss
#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif

[Setup]
AppId={{94FFBEAD-FCDE-4115-A2BB-1750C889106B}
AppName=Metascrub
AppVersion={#AppVersion}
AppPublisher=Vanguard Arts SRL
AppPublisherURL=https://github.com/VanguardArts/metascrub
AppSupportURL=https://vanguardarts.vip/contact
DefaultDirName={autopf}\metascrub
DefaultGroupName=Metascrub
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=metascrub-setup-windows
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\metascrub-gui.exe

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; \
    GroupDescription: "Additional shortcuts:"

[Files]
Source: "..\dist\metascrub-gui.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\metascrub-cli.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Metascrub"; Filename: "{app}\metascrub-gui.exe"
Name: "{autodesktop}\Metascrub"; Filename: "{app}\metascrub-gui.exe"; \
    Tasks: desktopicon

[Run]
Filename: "{app}\metascrub-gui.exe"; Description: "Launch Metascrub"; \
    Flags: nowait postinstall skipifsilent
; The in-app updater runs this installer silently and wants the app back.
Filename: "{app}\metascrub-gui.exe"; Flags: nowait runasoriginaluser; Check: Relaunch

[Code]
function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
