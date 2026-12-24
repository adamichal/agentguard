<#
.SYNOPSIS
  Sets up and starts the whole AgentGuard dev system on this PC: server, console, real agent, extension host.

  .\start.ps1                run everything (first run also installs; later runs skip what is already done)
  .\start.ps1 -Stop          stop what this script started (server, console, agent)
  .\start.ps1 -Mock          start the agent with the mock detector
  .\start.ps1 -Employee E-18 employee id to enroll (default E-17)
  .\start.ps1 -Reinstall     install the Python packages again
  .\start.ps1 -SkipExtension do not register the extension host
  .\start.ps1 -Autostart     also start the agent at Windows login (off by default)
  .\start.ps1 -NoBrowser     do not open Chrome pages
  .\start.ps1 -StopInstalled quit an INSTALLED AgentGuard (AgentGuard-Setup.exe) first; only one agent can run per user

  If scripts are blocked:  powershell -ExecutionPolicy Bypass -File .\start.ps1

  Development only: it uses the dev manager password of the local server.
  Loading the extension in Chrome (Load unpacked) cannot be automated: the script tells you what to click.
#>
param(
  [switch]$Stop,
  [switch]$Mock,
  [switch]$Reinstall,
  [switch]$SkipExtension,
  [switch]$Autostart,
  [switch]$NoBrowser,
  [switch]$StopInstalled,
  [string]$Employee = "E-17"
)
$ErrorActionPreference = "Stop"

$Root       = $PSScriptRoot
$Venv       = Join-Path $Root ".venv"
$Py         = Join-Path $Venv "Scripts\python.exe"
$RunDir     = Join-Path $env:LOCALAPPDATA "AgentGuard\dev-run"      # logs and pids, outside the repo
$PidFile    = Join-Path $RunDir "pids.txt"
$Marker     = Join-Path $Venv ".agentguard-deps"
$ExtId      = "ddkadcfaffefijndpiicnpejjahjnkik"                    # fixed by the "key" in extension/manifest.json
$ServerUrl  = "http://127.0.0.1:8000"
$ConsoleUrl = "http://localhost:5173"

function Step($t)  { Write-Host "`n== $t" -ForegroundColor Cyan }
function Ok($t)    { Write-Host "   ok: $t" -ForegroundColor Green }
function Note($t)  { Write-Host "   $t" -ForegroundColor Yellow }
function Fail($t)  { Write-Host "`nFAILED: $t" -ForegroundColor Red; exit 1 }

function Test-Url($url) {
  try { $null = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3; return $true } catch { return $false }
}
function Wait-Url($url, $seconds, $what) {
  for ($i = 0; $i -lt $seconds; $i++) { if (Test-Url $url) { return } ; Start-Sleep 1 }
  Fail "$what did not come up at $url within $seconds seconds. Look at the logs in $RunDir"
}
function Start-Logged($name, $file, $arguments, $workdir) {
  $p = Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $workdir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $RunDir "$name.log") -RedirectStandardError (Join-Path $RunDir "$name.err.log")
  Add-Content -Path $PidFile -Value $p.Id
  return $p
}
function Stop-Tree($id) { cmd /c "taskkill /PID $id /T /F >nul 2>&1" | Out-Null }
function Get-AgentProcs {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match ' -m agent(\s|$)' -and $_.CommandLine -notmatch 'enroll|register' }
}

New-Item -ItemType Directory -Force $RunDir | Out-Null

# ---------------------------------------------------------------- stop
if ($Stop) {
  Step "Stopping"
  if (Test-Path $PidFile) {
    foreach ($id in (Get-Content $PidFile)) { if ($id) { Stop-Tree $id } }
    Remove-Item $PidFile -Force
  }
  foreach ($p in @(Get-AgentProcs)) { Stop-Tree $p.ProcessId }
  Ok "server, console and agent stopped (anything this script started)"
  return
}

# ---------------------------------------------------------------- 0. tools
Step "Checking tools"
# the code needs Python 3.12 or newer (engine/vault uses syntax older versions reject)
$BasePy = $null
if (-not (Test-Path $Py)) {
  foreach ($cand in @(@("py", "-3.13"), @("py", "-3.12"), @("python"))) {
    if (-not (Get-Command $cand[0] -ErrorAction SilentlyContinue)) { continue }
    $extra = @($cand | Select-Object -Skip 1)
    $v = & $cand[0] @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0 -and $v -and [version]$v -ge [version]"3.12") { $BasePy = $cand; break }
  }
  if (-not $BasePy) { Fail "Python 3.12 or newer is needed (3.11 does not work). Install it from python.org and run again." }
}
if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) { Fail "Node.js (npm) is not installed." }
Ok "python and node found"

# ---------------------------------------------------------------- 0b. desktop apps (warnings only, nothing here stops the script)
Step "Desktop apps (Claude, ChatGPT)"
# Package names seen on a PC that has the apps: "Claude", "OpenAI.ChatGPT-Desktop" (ChatGPT Classic) and "OpenAI.Codex" (the new ChatGPT app).
# The capture itself watches the processes claude.exe, chatgpt.exe and "chatgpt classic.exe". An app installed some other way may be reported as
# "not found" here although it works, so this is a hint only.
$claudeApp  = Get-AppxPackage -Name "Claude" -ErrorAction SilentlyContinue
$chatgptApp = @("OpenAI.ChatGPT-Desktop", "OpenAI.Codex") | ForEach-Object { Get-AppxPackage -Name $_ -ErrorAction SilentlyContinue } | Select-Object -First 1
if ($claudeApp)  { Ok "Claude desktop is installed" }  else { Note "Claude desktop was not found by package name. Ignore this if it is installed another way; otherwise install it and sign in." }
if ($chatgptApp) { Ok "ChatGPT desktop is installed ($($chatgptApp.Name))" } else { Note "ChatGPT desktop was not found by package name. Ignore this if it is installed another way; otherwise install it and sign in." }
$wv2 = (Get-ItemProperty "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" -ErrorAction SilentlyContinue).pv
if (-not $wv2) { $wv2 = (Get-ItemProperty "HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" -ErrorAction SilentlyContinue).pv }
if ($wv2) { Ok "WebView2 runtime $wv2 (the approval window needs it)" }
else { Note "WebView2 runtime not found. The approval window may not open. Install the Evergreen runtime from Microsoft." }
Note "Both apps must be signed in. Restart an app that was already open before the agent started."

# ---------------------------------------------------------------- 1. install
Step "Python environment"
if (-not (Test-Path $Py)) {
  $extra = @($BasePy | Select-Object -Skip 1)
  & $BasePy[0] @extra -m venv $Venv
  if ($LASTEXITCODE -ne 0) { Fail "could not create the virtual environment" }
}
$ver = & $Py -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$ver -lt [version]"3.12") { Fail "The existing .venv uses Python $ver; 3.12 or newer is needed. Delete the .venv folder and run again." }
if ($Reinstall -or -not (Test-Path $Marker)) {
  Note "installing packages (first run takes a few minutes)..."
  # contracts first: it is a local package, not on PyPI, and the server needs it
  & $Py -m pip install -q -e (Join-Path $Root "contracts")
  if ($LASTEXITCODE -ne 0) { Fail "pip install contracts failed" }
  & $Py -m pip install -q -r (Join-Path $Root "requirements.txt") -r (Join-Path $Root "agent\requirements.txt") -e ((Join-Path $Root "server\api") + "[test]")
  if ($LASTEXITCODE -ne 0) { Fail "pip install requirements failed" }
  Set-Content -Path $Marker -Value (Get-Date -Format s)
}
Ok "python packages installed"

Step "Console packages"
$consoleDir = Join-Path $Root "server\console"
if (-not (Test-Path (Join-Path $consoleDir "node_modules"))) {
  Push-Location $consoleDir
  try { & npm.cmd install --no-audit --no-fund | Out-Null; if ($LASTEXITCODE -ne 0) { Fail "npm install failed" } } finally { Pop-Location }
}
Ok "npm packages installed"

# ---------------------------------------------------------------- 2. server
Step "Server"
if (Test-Url "$ServerUrl/healthz") { Ok "already running at $ServerUrl" }
else {
  $null = Start-Logged "server" $Py @("-m", "uvicorn", "app.main:app") (Join-Path $Root "server\api")
  Wait-Url "$ServerUrl/healthz" 40 "The server"
  Ok "running at $ServerUrl  (docs: $ServerUrl/docs)"
}

# ---------------------------------------------------------------- 3. console
Step "Console"
if (Test-Url $ConsoleUrl) { Ok "already running at $ConsoleUrl" }
else {
  $null = Start-Logged "console" "npm.cmd" @("run", "dev") $consoleDir
  Wait-Url $ConsoleUrl 40 "The console"
  Ok "running at $ConsoleUrl   (user: admin / password: admin-dev-password / TOTP secret: JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP)"
}

# ---------------------------------------------------------------- 4. enroll the agent
Step "Connecting the agent to the server"
$identity = Join-Path ($(if ($env:AGENTGUARD_HOME) { $env:AGENTGUARD_HOME } else { Join-Path $env:LOCALAPPDATA "AgentGuard" })) "identity.json"
$enrolled = $false
if (Test-Path $identity) { try { $enrolled = [bool]((Get-Content $identity -Raw | ConvertFrom-Json).server_url) } catch { } }
if ($enrolled) { Ok "this PC is already enrolled" }
else {
  $code = (& $Py (Join-Path $Root "scripts\dev_enroll.py") $Employee).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $code) { Fail "could not get an enrollment code from the server (see message above)" }
  Push-Location $Root
  try { & $Py -m agent enroll --server $ServerUrl --code $code --employee $Employee; if ($LASTEXITCODE -ne 0) { Fail "enrollment failed" } } finally { Pop-Location }
  Ok "enrolled as $Employee"
}

# ---------------------------------------------------------------- 5. agent
Step "Agent"
$installed = @(Get-Process -Name "agentguard-agent" -ErrorAction SilentlyContinue)
if ($installed.Count -gt 0) {
  if ($StopInstalled) {
    foreach ($p in $installed) { Stop-Tree $p.Id }
    foreach ($p in @(Get-Process -Name "agentguard-relay" -ErrorAction SilentlyContinue)) { Stop-Tree $p.Id }
    Start-Sleep 2
    if ($SkipExtension) { Ok "the installed AgentGuard was stopped (it starts again at your next login)" }
    else { Ok "the installed AgentGuard was stopped. This run also replaces its browser link and removes its autostart; run AgentGuard-Setup.exe again to restore them" }
  } else {
    Fail "An INSTALLED AgentGuard is running (agentguard-agent.exe) and only one agent can run per user. Quit it from the tray, or run: .\start.ps1 -StopInstalled"
  }
}
$startedAgent = $false
if (@(Get-AgentProcs).Count -gt 0) { Ok "already running (only one copy is allowed)"; Note "it was not started by this run, so desktop capture was not checked. Look for the green tray icon." }
else {
  $startedAgent = $true
  $agentArgs = @("-m", "agent"); if ($Mock) { $agentArgs += "--mock" }
  $null = Start-Logged "agent" $Py $agentArgs $Root
  Start-Sleep 6
  if (@(Get-AgentProcs).Count -eq 0) { Fail "the agent stopped right after starting. See $RunDir\agent.err.log" }
  Ok ("running " + $(if ($Mock) { "(mock detector)" } else { "(full detector)" }) + ". Look for the green tray icon.")
}
# desktop capture runs inside the agent: confirm it came up (the agent logs "desktop capture: running")
if ($startedAgent) {
  $captureUp = $false
  $errLog = Join-Path $RunDir "agent.err.log"
  for ($i = 0; $i -lt 20 -and -not $captureUp; $i++) {
    if ((Test-Path $errLog) -and (Select-String -Path $errLog -Pattern "desktop capture: running" -Quiet)) { $captureUp = $true } else { Start-Sleep 1 }
  }
  if ($captureUp) { Ok "desktop capture is running (Claude and ChatGPT desktop apps are watched)" }
  else { Note "desktop capture did not report 'running' yet. If the tray icon is red, quit from the tray and run the script again. Log: $errLog" }
}

# ---------------------------------------------------------------- 6. extension host
if (-not $SkipExtension) {
  Step "Extension host (Chrome and Edge, current user)"
  Push-Location $Root
  try { & $Py -m agent register --extension-id $ExtId --dev | Out-Null; if ($LASTEXITCODE -ne 0) { Fail "register failed" } } finally { Pop-Location }
  if (-not $Autostart) {
    Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "AgentGuard" -ErrorAction SilentlyContinue
    Ok "host registered (no autostart at login; use -Autostart to add it)"
  } else { Ok "host registered, agent will also start at login" }
}

# ---------------------------------------------------------------- done
Write-Host "`n=================================================================" -ForegroundColor Green
Write-Host " AgentGuard is running."
Write-Host "   Server   $ServerUrl/docs"
Write-Host "   Console  $ConsoleUrl"
Write-Host "   Logs     $RunDir"
Write-Host "   Stop     .\start.ps1 -Stop"
Write-Host "`n Test in the Claude or ChatGPT DESKTOP app (no browser needed):" -ForegroundColor Yellow
Write-Host "   1. Click in the message box and type a FULL name, the test ID 123456782 and a phone number (a lone first name is not found)."
Write-Host "   2. Press ENTER on the keyboard (sending with the mouse is NOT held)."
Write-Host "   3. The approval window opens (Hebrew). Approve all: the message is sent with PERSON_001 / ID_001 / PHONE_001."
Write-Host "   Restore an answer: tray icon, right-click, the restore item. Full guide: SETUP.md"
if (-not $SkipExtension) {
  Write-Host "`n One manual step (Chrome does not allow scripts to do it):" -ForegroundColor Yellow
  Write-Host "   1. chrome://extensions  ->  turn on 'Developer mode'"
  Write-Host "   2. 'Load unpacked'      ->  choose: $(Join-Path $Root 'extension')"
  Write-Host "   3. The extension id must be $ExtId"
  Write-Host "   4. Open claude.ai, type  'my id is 123456782'  and send: an approval window opens."
}
Write-Host "=================================================================" -ForegroundColor Green
if (-not $NoBrowser) {
  Start-Process $ConsoleUrl
  if (-not $SkipExtension) { try { Start-Process chrome "chrome://extensions" } catch { } }
}
