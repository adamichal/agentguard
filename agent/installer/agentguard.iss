; Inno Setup script. Per-user install: no administrator rights, no certificates, nothing system-wide.
; Build after PyInstaller (build OUTSIDE OneDrive, see agent/TESTING.md):
;   iscc /DSourceDir=%LOCALAPPDATA%\agentguard_build\dist\AgentGuard /DExtensionId=<32 letters a-p> /O%LOCALAPPDATA%\agentguard_build agent\installer\agentguard.iss
#ifndef SourceDir
  #define SourceDir "dist\AgentGuard"
#endif
#ifndef ServerUrl
  #define ServerUrl ""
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
; our own stop-agent.ps1 closes the agent first (below); Setup's built-in "close applications" cannot close a tray
; app that has no window, and in a silent install it aborts with exit code 5
CloseApplications=no

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
; stops the installed agent: used by Setup (extracted to {tmp}) and by the uninstaller (the copy in {app})
Source: "stop-agent.ps1"; DestDir: "{tmp}"; Flags: dontcopy
Source: "stop-agent.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Run]
; native messaging host (Chrome + Edge, HKCU) and autostart at login (HKCU Run), written by our own tested code
Filename: "{app}\agentguard-agent.exe"; \
  Parameters: "register --extension-id {#ExtensionId} --install-dir ""{app}"" --relay ""{app}\agentguard-relay.exe"""; \
  Flags: runhidden; StatusMsg: "Registering the browser connection..."
; enrollment (server address, company code, employee id) is done in [Code] after the files are installed
Filename: "{app}\agentguard-agent.exe"; Description: "Start AgentGuard now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\agentguard-agent.exe"; Parameters: "unregister --install-dir ""{app}"""; Flags: runhidden; RunOnceId: "AgentGuardUnregister"

[Code]
// Enrollment page. Silent installs pass /SERVER=... /CODE=... /EMPLOYEE=...  An empty code installs without enrolling.
var
  EnrollPage: TInputQueryWizardPage;
  StoppedAgent, SetupCompleted, AgentRestarted: Boolean;

// stop-agent.ps1: 0 = nothing was running, 10 = it was running and is stopped, anything else = could not stop it
function RunStopScript(ScriptPath, AppDir: String): Integer;
var
  Rc: Integer;
begin
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
       '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + ScriptPath + '" -App "' + AppDir + '"',
       '', SW_HIDE, ewWaitUntilTerminated, Rc) then
    Rc := 1;
  Result := Rc;
end;

procedure StartAgent;
var
  Rc: Integer;
begin
  // a second copy exits at once (one agent per user), so this is safe when the old one is still up
  Exec(ExpandConstant('{app}\agentguard-agent.exe'), '', '', SW_SHOWNORMAL, ewNoWait, Rc);
  AgentRestarted := True;
end;

// Before any file is copied: close the installed agent (and its children) and the relay, only those that run from the
// install folder. If it cannot be closed, stop here with a clear message: nothing was changed.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Rc: Integer;
begin
  Result := '';
  ExtractTemporaryFile('stop-agent.ps1');
  Rc := RunStopScript(ExpandConstant('{tmp}\stop-agent.ps1'), ExpandConstant('{app}'));
  if Rc = 10 then
    StoppedAgent := True
  else if Rc <> 0 then
  begin
    StoppedAgent := True;  // maybe half closed: DeinitializeSetup starts the installed one again
    Result := 'AgentGuard is running and could not be closed, so it was not updated. Quit AgentGuard from the tray icon and run Setup again.';
  end;
end;

// Runs after the employee confirmed the uninstall. (InitializeUninstall runs before that question, and answering "No"
// would leave the agent stopped.)
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Script, AppDir: String;
  Rc: Integer;
begin
  if CurUninstallStep <> usAppMutexCheck then Exit;
  AppDir := RemoveBackslash(ExtractFilePath(ExpandConstant('{uninstallexe}')));   // the install folder
  Script := AppDir + '\stop-agent.ps1';
  if not FileExists(Script) then Exit;
  Rc := RunStopScript(Script, AppDir);
  if (Rc <> 0) and (Rc <> 10) then
  begin
    if not UninstallSilent then      // nobody is there to click in a silent uninstall
      MsgBox('AgentGuard is running and could not be closed. Quit it from the tray icon and run the uninstaller again.', mbError, MB_OK);
    Abort;
  end;
end;

// If we closed the agent and the setup did not finish (error or cancel), start the installed one again.
procedure DeinitializeSetup;
begin
  if StoppedAgent and (not AgentRestarted) and (not SetupCompleted) then StartAgent;
end;

function ParamOr(Name, Def: String): String;
begin
  Result := ExpandConstant('{param:' + Name + '|' + Def + '}');
end;

procedure InitializeWizard;
begin
  EnrollPage := CreateInputQueryPage(wpSelectDir, 'Connect to your organization',
    'Enter the details your administrator gave you',
    'Leave the code empty to install without connecting; the agent then uses the default policy and keeps events on this PC.');
  EnrollPage.Add('Server address (https://...):', False);
  EnrollPage.Add('Enrollment code:', False);
  EnrollPage.Add('Employee ID:', False);
  EnrollPage.Values[0] := ParamOr('SERVER', '{#ServerUrl}');
  EnrollPage.Values[1] := ParamOr('CODE', '');
  EnrollPage.Values[2] := ParamOr('EMPLOYEE', '');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  I: Integer;
begin
  Result := True;
  if CurPageID <> EnrollPage.ID then Exit;
  for I := 0 to 2 do
    if Pos('"', EnrollPage.Values[I]) > 0 then
    begin
      MsgBox('Quotation marks are not allowed here.', mbError, MB_OK);
      Result := False;
      Exit;
    end;
  if (Trim(EnrollPage.Values[1]) <> '') and
     ((Trim(EnrollPage.Values[0]) = '') or (Trim(EnrollPage.Values[2]) = '')) then
  begin
    MsgBox('Please fill in the server address, the code and the employee ID (or clear the code to skip).', mbError, MB_OK);
    Result := False;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Rc: Integer;
  Msg: AnsiString;
  OutFile, Args: String;
  Stop: Boolean;
begin
  if CurStep = ssDone then
  begin
    SetupCompleted := True;
    // a silent update must not leave the employee without protection: start it again if it was running
    if StoppedAgent and WizardSilent and (not AgentRestarted) then StartAgent;
    Exit;
  end;
  if CurStep <> ssPostInstall then Exit;
  if Trim(EnrollPage.Values[1]) = '' then Exit;
  OutFile := ExpandConstant('{tmp}\enroll_result.txt');
  Args := 'enroll --server "' + Trim(EnrollPage.Values[0]) + '" --code "' + Trim(EnrollPage.Values[1]) +
          '" --employee "' + Trim(EnrollPage.Values[2]) + '" --out "' + OutFile + '"';
  repeat
    Stop := True;
    DeleteFile(OutFile);
    if not Exec(ExpandConstant('{app}\agentguard-agent.exe'), Args, '', SW_HIDE, ewWaitUntilTerminated, Rc) then
      Rc := 1;
    if Rc <> 0 then
    begin
      Msg := 'Enrollment did not complete.';
      LoadStringFromFile(OutFile, Msg);
      if not WizardSilent then
        Stop := MsgBox(Msg + #13#10#13#10 + 'Retry? (Cancel installs without connecting; run the installer again later.)',
                       mbError, MB_RETRYCANCEL) = IDCANCEL;
    end;
  until Stop;
end;
