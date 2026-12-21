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

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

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
