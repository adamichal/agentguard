# Used by Setup and by the uninstaller (agentguard.iss): stops AgentGuard processes that run from the INSTALL folder.
# Only processes whose executable lies under -App are stopped (and their child processes). A developer's
# `python -m agent` and another user's AgentGuard are never touched. It does not touch user data (vault, identity, logs).
# Exit code: 0 = nothing was running, 10 = it was running and is now stopped, 1 = something could not be stopped.
param([Parameter(Mandatory = $true)][string]$App)
$ErrorActionPreference = 'Stop'
$prefix = $App.TrimEnd('\') + '\'
try {
  $all = @(Get-CimInstance Win32_Process)
  $born = @{}
  foreach ($p in $all) { $born[[int]$p.ProcessId] = $p.CreationDate }
  # Windows reuses process ids, and a process keeps the id of a parent that ended long ago. So a parent is real only if
  # it is not younger than the child. Without this check an orphan such as explorer.exe could look like our child.
  function Test-Child($p) {
    $parentBorn = $born[[int]$p.ParentProcessId]
    return ($null -ne $parentBorn) -and ($null -ne $p.CreationDate) -and ($parentBorn -le $p.CreationDate)
  }
  # never stop ourselves or the program that started us: the uninstaller (unins000.exe) also lives in the install folder
  $keep = New-Object 'System.Collections.Generic.HashSet[int]'
  $cur = [int]$PID
  while ($cur -gt 0 -and $keep.Add($cur)) {
    $parent = $all | Where-Object { [int]$_.ProcessId -eq $cur } | Select-Object -First 1
    if (-not $parent -or -not (Test-Child $parent)) { break }
    $cur = [int]$parent.ParentProcessId
  }
  $ids = New-Object 'System.Collections.Generic.HashSet[int]'
  foreach ($p in $all) {
    if ($p.ExecutablePath -and $p.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -and -not $keep.Contains([int]$p.ProcessId)) {
      [void]$ids.Add([int]$p.ProcessId)
    }
  }
  if ($ids.Count -eq 0) { exit 0 }
  do {                                           # add the child processes (window, capture, badge...)
    $before = $ids.Count
    foreach ($p in $all) { if ($ids.Contains([int]$p.ParentProcessId) -and (Test-Child $p)) { [void]$ids.Add([int]$p.ProcessId) } }
  } while ($ids.Count -gt $before)
  foreach ($k in $keep) { [void]$ids.Remove($k) }
  foreach ($id in @($ids)) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
  for ($i = 0; $i -lt 40; $i++) {                # wait up to 10 s until they are gone
    $left = @($ids | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
    if ($left.Count -eq 0) { exit 10 }
    Start-Sleep -Milliseconds 250
  }
  exit 1
} catch { exit 1 }
