; Inno Setup script. Per-user install: no administrator rights, no certificates, nothing system-wide.
; Build after PyInstaller (build OUTSIDE OneDrive, see agent/TESTING.md):
;   iscc /DSourceDir=%LOCALAPPDATA%\agentguard_build\dist\AgentGuard /DExtensionId=<32 letters a-p> /O%LOCALAPPDATA%\agentguard_build agent\installer\agentguard.iss
#ifndef SourceDir
  #define SourceDir "dist\AgentGuard"
#endif
#ifndef ExtensionId
  #define ExtensionId "REPLACE_WITH_PINNED_EXTENSION_ID"
#endif

[Setup]
AppName=AgentGuard
AppVersion=0.1.0
DefaultDirName={localappdata}\AgentGuard\app
DefaultGroupName=AgentGuard
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=AgentGuard-Setup
DisableProgramGroupPage=yes
UninstallDisplayName=AgentGuard

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Run]
; native messaging host (Chrome + Edge, HKCU) and autostart at login (HKCU Run), written by our own tested code
Filename: "{app}\agentguard-agent.exe"; \
  Parameters: "register --extension-id {#ExtensionId} --install-dir ""{app}"" --relay ""{app}\agentguard-relay.exe"""; \
  Flags: runhidden; StatusMsg: "Registering the browser connection..."
; optional enrollment with the company code, asked in a page of the wizard (TODO: wizard page + --server from the company)
Filename: "{app}\agentguard-agent.exe"; Description: "Start AgentGuard now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\agentguard-agent.exe"; Parameters: "unregister --install-dir ""{app}"""; Flags: runhidden; RunOnceId: "AgentGuardUnregister"
