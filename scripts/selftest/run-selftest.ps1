<#
.SYNOPSIS
  Validates scripts/orchestrator.ps1 and scripts/monitor.ps1 in a disposable repository under
  $env:TEMP\orchtest, with a fake kiro-cli (fake-kiro.cmd) and a local bare repository as "origin".
  Nothing in the real project repository is touched.
#>
$ErrorActionPreference = 'Continue'
$here = $PSScriptRoot
$src = Split-Path $here -Parent
$root = Join-Path $env:TEMP 'orchtest'
$demo = Join-Path $root 'demo'
$origin = Join-Path $root 'origin.git'
$fake = Join-Path $here 'fake-kiro.cmd'
$results = New-Object System.Collections.Generic.List[string]
$failures = 0

function Check([string]$Name, [bool]$Ok, [string]$Detail = '') {
    $line = ('{0}  {1}  {2}' -f $(if ($Ok) { 'PASS' } else { 'FAIL' }), $Name, $Detail)
    $script:results.Add($line); Write-Host $line
    if (-not $Ok) { $script:failures++ }
}
function DGit([string[]]$A) { $o = & git -C $demo @A 2>$null; return (($o | ForEach-Object { "$_" }) -join "`n").Trim() }
function IsAnc([string]$Sha) { & git -C $demo merge-base --is-ancestor $Sha main 2>$null; return ($LASTEXITCODE -eq 0) }
function State { return (Get-Content (Join-Path $demo '.agent-loop\state.json') -Raw | ConvertFrom-Json) }
function Run-Orch([string[]]$Extra) {
    $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $demo 'scripts\orchestrator.ps1'), '-KiroCli', $fake) + $Extra
    $p = Start-Process powershell -ArgumentList $a -WorkingDirectory $demo -PassThru -Wait -NoNewWindow `
        -RedirectStandardOutput (Join-Path $root "orch-$([guid]::NewGuid().ToString('N').Substring(0,6)).out") -RedirectStandardError (Join-Path $root 'orch.err')
    return $p.ExitCode
}

# ---- fresh disposable environment (only inside $env:TEMP\orchtest) ----
Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match 'orchtest\\demo|fake_kiro\.py' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
for ($i = 0; $i -lt 5 -and (Test-Path $root); $i++) {
    if ((Resolve-Path $root).Path -notlike "$env:TEMP*") { throw "refusing to delete $root" }
    Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue
    if (Test-Path $root) { Start-Sleep 2 }
}
if (Test-Path $root) { Write-Host "ABORT: could not remove $root (files in use)"; exit 99 }
New-Item -ItemType Directory -Force (Join-Path $demo 'scripts') | Out-Null
& git init -q --bare $origin
& git -C $demo init -q -b main
Copy-Item (Join-Path $src 'orchestrator.ps1'), (Join-Path $src 'monitor.ps1') (Join-Path $demo 'scripts')
Copy-Item (Join-Path $here 'tasks.selftest.json') (Join-Path $demo 'scripts\tasks.json')
Set-Content (Join-Path $demo 'project.txt') 'demo project'
Set-Content (Join-Path $demo '.gitignore') '.agent-loop/'
& git -C $demo add -A 2>$null; & git -C $demo -c core.safecrlf=false commit -q -m init
& git -C $demo remote add origin $origin

# ---- 1. syntax ----
foreach ($f in 'orchestrator.ps1', 'monitor.ps1') {
    $e = $null; $null = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $src $f), [ref]$null, [ref]$e)
    Check "syntax $f" ($e.Count -eq 0) "$($e.Count) parse errors"
}

# ---- 2. dry run writes nothing ----
$code = Run-Orch @('-DryRun')
Check 'dry run exit 0' ($code -eq 0) "exit $code"
Check 'dry run created no .agent-loop' (-not (Test-Path (Join-Path $demo '.agent-loop')))
Check 'dry run created no worktree' (-not (Test-Path (Join-Path $root 'demo-worktree-T-001')))

# ---- 3. crash during coding, orphan agent left behind ----
$env:FAKE_SLOW_T001 = '1'
$a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $demo 'scripts\orchestrator.ps1'), '-KiroCli', $fake, '-TaskId', 'T-001')
$p = Start-Process powershell -ArgumentList $a -WorkingDirectory $demo -PassThru -WindowStyle Hidden
Remove-Item Env:FAKE_SLOW_T001
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    Start-Sleep 2
    if (Test-Path (Join-Path $demo '.agent-loop\state.json')) { if ((State).tasks.'T-001'.phase -eq 'CODING') { break } }
}
Start-Sleep 3
Stop-Process -Id $p.Id -Force      # crash the orchestrator only; the agent keeps running
$s = State
Check 'crash left T-001 IN_PROGRESS/CODING' ($s.tasks.'T-001'.status -eq 'IN_PROGRESS' -and $s.tasks.'T-001'.phase -eq 'CODING')
Check 'crash left a stale lock' (Test-Path (Join-Path $demo '.agent-loop\orchestrator.lock'))
$orphanPid = [int]$s.child_process.pid
Check 'agent process still alive after crash' ($null -ne (Get-Process -Id $orphanPid -ErrorAction SilentlyContinue)) "pid $orphanPid"

# ---- 4. lock refuses a second live orchestrator ----
$lockFile = Join-Path $demo '.agent-loop\orchestrator.lock'
$saved = Get-Content $lockFile -Raw
Set-Content $lockFile ('{"pid": ' + $PID + ', "started": "now"}')
$code = Run-Orch @('-Once')
Check 'second orchestrator refused while lock holder alive' ($code -ne 0) "exit $code"
Set-Content $lockFile $saved

# ---- 5. restart: recovery + full autonomous run ----
$outage = Join-Path $root 'outage.txt'; Set-Content $outage '2'; $env:FAKE_OUTAGE_FILE = $outage
$code = Run-Orch @('-CoderTimeoutMinutes', '0.1', '-PollIntervalSeconds', '1', '-BackoffBaseSeconds', '2')
Remove-Item Env:FAKE_OUTAGE_FILE
Check 'full run exit 0' ($code -eq 0) "exit $code"
$s = State
$ev = Get-Content (Join-Path $demo '.agent-loop\events.log') -Raw
Check 'orphaned agent stopped on restart' ($ev -match 'Stopped orphaned') ''
Check 'interrupted task recovered' ($ev -match 'T-001.*Recovered after interruption')
Check 'no stale lock after exit' (-not (Test-Path $lockFile))
function St($id) { return $s.tasks.$id }
Check 'T-001 MERGED (happy path)' ((St 'T-001').status -eq 'MERGED')
Check 'transient outage: 2 waits logged' (([regex]::Matches($ev, 'Transient agent service error')).Count -eq 2)
Check 'transient outage did not use attempts (1 crashed run + 1 real run = 2)' ((St 'T-001').attempts -eq 2) "attempts $((St 'T-001').attempts)"
Check 'outage counter back to 0 after recovery' ((St 'T-001').transient_failures -eq 0)
Check 'T-002 MERGED in round 2 (fix cycle)' ((St 'T-002').status -eq 'MERGED' -and (St 'T-002').round -eq 2) "status $((St 'T-002').status) round $((St 'T-002').round)"
Check 'T-002 r1 fix order saved' (Test-Path (Join-Path $demo '.agent-loop\reports\T-002\r1-fix-order.md'))
Check 'T-002 unauthorized path quarantined' (Test-Path (Join-Path $demo '.agent-loop\reports\T-002\r1-quarantine\other\x.txt'))
Check 'T-002 unauthorized path never reached main' ((DGit @('ls-tree', '-r', '--name-only', 'main')) -notmatch 'other/x.txt')
Check 'T-003 ESCALATED after max_rounds=2' ((St 'T-003').status -eq 'ESCALATED' -and (St 'T-003').round -eq 2 -and (Test-Path (Join-Path $demo '.agent-loop\escalations\T-003-r2.md')))
Check 'T-004 ESCALATED (dependency escalated)' ((St 'T-004').status -eq 'ESCALATED' -and (St 'T-004').escalation_reason -match 'dependency T-003')
Check 'T-005 ESCALATED (malformed judge, never PASS)' ((St 'T-005').status -eq 'ESCALATED' -and (St 'T-005').latest_verdict -eq 'INVALID')
Check 'T-005 judge retried 3 times' (@(Get-ChildItem (Join-Path $demo '.agent-loop\reports\T-005') -Filter 'r1-judge-a*.stdout.log').Count -eq 3)
Check 'T-006 MERGED after secret blocked in r1' ((St 'T-006').status -eq 'MERGED' -and (St 'T-006').round -eq 2)
Check 'T-006 r1 PASS overridden to FAIL' ((Get-Content (Join-Path $demo '.agent-loop\reports\T-006\r1-verdict.md') -Raw) -match 'Orchestrator override')
Check 'no .env in any main commit' ((DGit @('log', 'main', '--all', '--name-only', '--format=')) -notmatch '\.env')
Check 'T-007 ESCALATED (coder timeout x3)' ((St 'T-007').status -eq 'ESCALATED' -and (St 'T-007').escalation_reason -match 'invocation failed') "$((St 'T-007').escalation_reason)"
Check 'T-008/T-009 ESCALATED (cycle)' ((St 'T-008').status -eq 'ESCALATED' -and (St 'T-009').status -eq 'ESCALATED')
$merges = @((DGit @('log', '--merges', '--format=%s', 'main')) -split "`n" | Where-Object { $_ -like 'Merge T-*' })
Check 'exactly 3 task merges in main' ($merges.Count -eq 3) ($merges -join '; ')
foreach ($id in 'T-001', 'T-002', 'T-006') {
    $t = St $id
    $isAnc = IsAnc $t.latest_tested_sha
    Check "$id merged SHA == tested SHA, in main" ($t.latest_tested_sha -eq $t.latest_commit_sha -and $isAnc)
}
foreach ($id in 'T-003', 'T-005', 'T-007') {
    $t = St $id
    $inMain = $false
    if ($t.latest_commit_sha) { $inMain = IsAnc $t.latest_commit_sha }
    Check "$id escalated work not merged" (-not $inMain) "commit '$($t.latest_commit_sha)'"
}
Check 'merged task worktrees removed' (-not (Test-Path (Join-Path $root 'demo-worktree-T-001')))
Check 'sandbox is detached' ((& git -C (Join-Path $root 'demo-qa-sandbox') symbolic-ref -q HEAD 2>$null) -eq $null)
Check 'origin main == local main (push)' ((& git -C $origin rev-parse main) -eq (DGit @('rev-parse', 'main')))
Check '.agent-loop never pushed' (((& git -C $origin ls-tree -r --name-only main) -join "`n") -notmatch '\.agent-loop')
Check 'final report written' (Test-Path (Join-Path $demo '.agent-loop\final-report.md'))

# ---- 6. monitor ----
$mon = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $demo 'scripts\monitor.ps1') -Once 2>&1 | Out-String
Check 'monitor -Once renders all sections' ($mon -match 'MERGED:\s+3 / 9' -and $mon -match 'RECENT EVENTS' -and $mon -match 'ESCALATIONS' -and $mon -match 'ACTIVE AGENT' -and $mon -match 'GITHUB STATUS')
Set-Content (Join-Path $root 'monitor-once.txt') $mon

Write-Host ''
Write-Host "SELFTEST: $($results.Count - $failures) passed, $failures failed"
Set-Content (Join-Path $root 'selftest-results.txt') ($results -join "`n")
exit $failures
