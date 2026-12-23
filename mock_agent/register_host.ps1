<#
.SYNOPSIS
  Registers the mock agent as the Native Messaging host "com.agentguard.agent" for Chrome and Edge
  (current user only, no admin rights). The extension id is derived from the "key" in
  extension/manifest.json, so it is the same on every machine.

  .\register_host.ps1              install / refresh
  .\register_host.ps1 -Uninstall   remove the registry keys and the generated files
  .\register_host.ps1 -Python C:\path\python.exe   use a specific interpreter
  .\register_host.ps1 -DelayMs 3000   make the mock agent answer slowly (to watch the extension wait)
#>
param(
  [switch]$Uninstall,
  [string]$Python,
  [int]$DelayMs = 0
)
$ErrorActionPreference = "Stop"

$HostName = "com.agentguard.agent"
$Repo     = Split-Path -Parent $PSScriptRoot
$Dir      = Join-Path $env:LOCALAPPDATA "AgentGuard"
$Bat      = Join-Path $Dir "run_mock_host.bat"
$Json     = Join-Path $Dir "$HostName.json"
$Keys     = @(
  "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName",
  "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\$HostName"
)

if ($Uninstall) {
  foreach ($k in $Keys) { if (Test-Path $k) { Remove-Item $k -Recurse -Force; Write-Host "removed $k" } }
  foreach ($f in @($Bat, $Json)) { if (Test-Path $f) { Remove-Item $f -Force; Write-Host "removed $f" } }
  return
}

# --- extension id from the public key in the manifest (Chrome: sha256 of the DER key, first 16 bytes, a-p)
$manifest = Get-Content (Join-Path $Repo "extension\manifest.json") -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $manifest.key) { throw "extension/manifest.json has no 'key'; the extension id would change on every load." }
$sha = [System.Security.Cryptography.SHA256]::Create().ComputeHash([Convert]::FromBase64String($manifest.key))
$extId = -join ($sha[0..15] | ForEach-Object { [char](97 + ($_ -shr 4)); [char](97 + ($_ -band 15)) })

# --- interpreter
if (-not $Python) { $Python = (Get-Command python -ErrorAction Stop).Source }
if (-not (Test-Path $Python)) { throw "python not found: $Python" }
& $Python -c "import pydantic" 2>$null
if ($LASTEXITCODE -ne 0) { throw "$Python cannot import pydantic (pip install pydantic)." }

New-Item -ItemType Directory -Force $Dir | Out-Null

# Chrome starts the host with its own working directory, so the launcher pins it to the repo.
# stdout belongs to the protocol: nothing else may be echoed in this file.
@"
@echo off
set AGENTGUARD_MOCK_DELAY_MS=$DelayMs
cd /d "$Repo"
"$Python" -m mock_agent.nm_host
"@ | Set-Content -Path $Bat -Encoding ASCII

[ordered]@{
  name            = $HostName
  description     = "AgentGuard mock agent"
  path            = $Bat
  type            = "stdio"
  allowed_origins = @("chrome-extension://$extId/")
} | ConvertTo-Json | Set-Content -Path $Json -Encoding UTF8

foreach ($k in $Keys) {
  New-Item -Path $k -Force | Out-Null
  Set-ItemProperty -Path $k -Name "(default)" -Value $Json
}

Write-Host "extension id : $extId"
Write-Host "host manifest: $Json"
Write-Host "launcher     : $Bat"
Write-Host "mock delay   : $DelayMs ms"
Write-Host "registered for Chrome and Edge (current user)."
