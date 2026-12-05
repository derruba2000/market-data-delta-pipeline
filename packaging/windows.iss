#ifndef AppVersion
  #error AppVersion must be supplied
#endif

[Setup]
AppId={{8B6E4A1C-9D2F-4E7A-B1C3-5F2A7D9E4C10}
AppName=market-data-delta-pipeline
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\market-data-delta-pipeline
DefaultGroupName=market-data-delta-pipeline
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=market-data-delta-pipeline-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes

[Files]
Source: "..\dist\market-data-delta-pipeline\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
