; Compiled by tools/package_windows.py after standalone verification.
#ifndef AppVersion
  #error AppVersion must come from pyproject.toml
#endif
#ifndef ReleaseDir
  #error ReleaseDir is required
#endif
#ifndef OutputDir
  #error OutputDir is required
#endif

[Setup]
AppId={{D6D88B86-7EA2-4B2D-B774-8899D542ACD1}
AppName=VELUM
AppVersion={#AppVersion}
AppPublisher=Concordant Atelier
AppComments=VELUM — The Veiled Page — Redaction, Proof & Print
DefaultDirName={localappdata}\Programs\VELUM
DefaultGroupName=VELUM
PrivilegesRequired=lowest
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
OutputDir={#OutputDir}
OutputBaseFilename=VELUM-{#AppVersion}-Setup-windows-arm64
SetupIconFile=..\assets\velum.ico
UninstallDisplayIcon={app}\VELUM.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes
RestartApplications=no
DisableProgramGroupPage=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "sessionassociation"; Description: "Associate .velum editable sessions with VELUM"

[Files]
Source: "{#ReleaseDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\VELUM"; Filename: "{app}\VELUM.exe"; WorkingDir: "{app}"; AppUserModelID: "ConcordantAtelier.VELUM"
Name: "{autodesktop}\VELUM"; Filename: "{app}\VELUM.exe"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "ConcordantAtelier.VELUM"

[Registry]
; Register only VELUM's own format, never ordinary PDFs or Windows UserChoice.
Root: HKCU; Subkey: "Software\Classes\.velum"; ValueType: string; ValueName: ""; ValueData: "ConcordantAtelier.VELUM.Session"; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: sessionassociation
Root: HKCU; Subkey: "Software\Classes\.velum\OpenWithProgids"; ValueType: string; ValueName: "ConcordantAtelier.VELUM.Session"; ValueData: ""; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: sessionassociation
Root: HKCU; Subkey: "Software\Classes\ConcordantAtelier.VELUM.Session"; ValueType: string; ValueData: "VELUM Editable Session"; Flags: uninsdeletekey; Tasks: sessionassociation
Root: HKCU; Subkey: "Software\Classes\ConcordantAtelier.VELUM.Session\DefaultIcon"; ValueType: string; ValueData: "{app}\VELUM.exe,0"; Tasks: sessionassociation
Root: HKCU; Subkey: "Software\Classes\ConcordantAtelier.VELUM.Session\shell\open\command"; ValueType: string; ValueData: """{app}\VELUM.exe"" ""%1"""; Tasks: sessionassociation

[Run]
Filename: "{app}\VELUM.exe"; Description: "Launch VELUM"; Flags: nowait postinstall skipifsilent

; Intentionally no [UninstallDelete]: user-created PDFs and sessions are not owned files.
