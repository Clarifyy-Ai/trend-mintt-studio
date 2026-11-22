; Inno Setup script for TMI Studio (per-user install, no admin).
; Build with: .venv\Scripts\python.exe tools\build_installer.py
#define AppName "TMI Studio"
#ifndef AppVersion
  #define AppVersion "0.5.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist-web\TMI Studio"
#endif
#ifndef ExtrasDir
  #define ExtrasDir "..\dist-v0414\TMI Studio 0.4.8"
#endif
#define AppExe "TMI Studio.exe"

[Setup]
AppId={{6D3A0F2E-7B1C-4E55-9A2B-5C1E0D7F7A11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Trend Mintt
DefaultDirName={localappdata}\Programs\TMI Studio
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
DisableProgramGroupPage=yes
OutputDir=..\releases
OutputBaseFilename=TMI-Studio-Setup-{#AppVersion}
SetupIconFile=..\brand\trend_mintt_icon.ico
UninstallDisplayIcon={app}\trend_mintt_icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Support folders: only copied if the web build did not already ship them.
Source: "{#ExtrasDir}\assets\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist
Source: "{#ExtrasDir}\brand\*";  DestDir: "{app}\brand";  Flags: ignoreversion recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist
Source: "{#ExtrasDir}\config\*"; DestDir: "{app}\config"; Flags: ignoreversion recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist
Source: "{#ExtrasDir}\docs\*";   DestDir: "{app}\docs";   Flags: ignoreversion recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist
Source: "{#ExtrasDir}\tools\*";  DestDir: "{app}\tools";  Flags: ignoreversion recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist
Source: "..\brand\trend_mintt_icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\trend_mintt_icon.ico"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\trend_mintt_icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

; User data lives in %LOCALAPPDATA%\TrendMinttStudio and is intentionally NOT removed
; on uninstall (no [UninstallDelete] entry for it). Only {app} is removed.
