<#
.SYNOPSIS
  Local single-developer autonomous orchestrator.
  Kiro Auto (model "auto") implements, Claude Opus 5.5 judges, this script tests, commits and merges.

.DESCRIPTION
  Reads scripts/tasks.json, keeps state in .agent-loop/, runs each task in its own git worktree
  (../<repo>-worktree-<TaskId>, branch task/<TaskId>), tests the exact committed SHA in a detached
  QA sandbox (../<repo>-qa-sandbox), asks the judge for PASS/FAIL/ESCALATE and merges into local
  main only after PASS on the same SHA with acceptance exit code 0.

  Verified CLI syntax (kiro-cli 3.7.1). The prompt is passed on standard input:
    Judge : kiro-cli chat --model claude-opus-5.5 --no-interactive --trust-all-tools --trust-workspace
    Coder : kiro-cli chat --model auto --v2 --no-interactive --trust-all-tools
  ("--agent auto" does not exist in 3.7.1: Auto is a model, selected with --model auto.)

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\orchestrator.ps1
  powershell -ExecutionPolicy Bypass -File scripts\orchestrator.ps1 -DryRun
  powershell -ExecutionPolicy Bypass -File scripts\orchestrator.ps1 -TaskId T-003 -Once
#>
[CmdletBinding()]
param(
    [switch]$Once,
    [int]$PollIntervalSeconds = 15,
    [string]$TaskId,
    [switch]$DryRun,
    [string]$RepoRoot,
    [string]$TasksFile,
    [string]$KiroCli = 'kiro-cli',
    [string]$OpusModel = 'claude-opus-5.5',
    [string]$AutoModel = 'auto',
    [double]$CoderTimeoutMinutes = 30,
    [double]$JudgeTimeoutMinutes = 15,
    [double]$AcceptanceTimeoutMinutes = 30,
    [int]$JudgeRetries = 2,
    [int]$CoderRetries = 2,
    [int]$MaxTransientRetries = 12,
    [int]$BackoffBaseSeconds = 60,
    [string]$GitHubRepoName = 'chronosml',
    [switch]$NoGitHub
)

Set-StrictMode -Version 1
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1: without this, ConvertTo-Json may serialize arrays as {"value":[...],"Count":n}.
Remove-TypeData System.Array -ErrorAction SilentlyContinue
# Unattended run: git must fail instead of opening a credential prompt or editor.
$env:GIT_TERMINAL_PROMPT = '0'
$env:GCM_INTERACTIVE = 'never'
$env:GIT_EDITOR = 'true'

# ----------------------------------------------------------------------------------------------
# Paths and constants
# ----------------------------------------------------------------------------------------------
if (-not $RepoRoot) { $RepoRoot = Join-Path $PSScriptRoot '..' }
$script:Repo        = (Resolve-Path -LiteralPath $RepoRoot).Path.TrimEnd('\')
if (-not $TasksFile) { $TasksFile = Join-Path $script:Repo 'scripts\tasks.json' }
$script:RepoName    = Split-Path $script:Repo -Leaf
$script:Parent      = Split-Path $script:Repo -Parent
$script:LoopDir     = Join-Path $script:Repo '.agent-loop'
$script:StateFile   = Join-Path $script:LoopDir 'state.json'
$script:EventsFile  = Join-Path $script:LoopDir 'events.log'
$script:ActiveFile  = Join-Path $script:LoopDir 'active.json'
$script:ReportsDir  = Join-Path $script:LoopDir 'reports'
$script:EscDir      = Join-Path $script:LoopDir 'escalations'
$script:LogsDir     = Join-Path $script:LoopDir 'logs'
$script:LockFile    = Join-Path $script:LoopDir 'orchestrator.lock'
$script:SandboxDir  = Join-Path $script:Parent "$($script:RepoName)-qa-sandbox"
$script:SandboxMarker = '.orchestrator-sandbox'
$script:Utf8        = New-Object System.Text.UTF8Encoding($false)
$script:EmptyTree   = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
$script:State       = $null
$script:Tasks       = @()
$script:KiroExe     = $null
$script:LockHeld    = $false

# Paths never staged and never counted as task changes (orchestrator state, agent configuration).
$script:ExcludedPrefixes = @('.agent-loop/', '.kiro/')
$script:ExcludedFiles    = @('.orchestrator-sandbox')

# Secret detection (staged content before commit, and full range before push).
$script:SecretPatterns = @(
    '-----BEGIN [A-Z ]*PRIVATE KEY-----',
    'AKIA[0-9A-Z]{16}',
    '\bgh[pousr]_[A-Za-z0-9]{30,}',
    '\bgithub_pat_[A-Za-z0-9_]{40,}',
    '\bxox[baprs]-[A-Za-z0-9-]{10,}',
    '\bsk-[A-Za-z0-9]{32,}',
    '(?i)aws_secret_access_key\s*[=:]\s*[A-Za-z0-9/+]{40}\b'
)
$script:ForbiddenFilePatterns = @(
    '(^|/)\.env$', '(^|/)\.env\.(local|prod|production|secret|secrets)$',
    '\.pem$', '\.key$', '\.p12$', '\.pfx$', '(^|/)id_(rsa|dsa|ecdsa|ed25519)$'
)

$script:TerminalStatuses = @('MERGED', 'ESCALATED')

# ----------------------------------------------------------------------------------------------
# Generic helpers
# ----------------------------------------------------------------------------------------------
function Get-Now { (Get-Date).ToString('o') }

function Write-Utf8([string]$Path, [string]$Text) {
    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, $Text, $script:Utf8)
}

function Read-Utf8([string]$Path) {
    # Opens with FileShare.ReadWrite so a log still held open by a killed or running child process can be read.
    if ($Path -and (Test-Path -LiteralPath $Path)) {
        $share = [IO.FileShare]([int][IO.FileShare]::ReadWrite + [int][IO.FileShare]::Delete)
        $fs = New-Object IO.FileStream($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $share)
        try { $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8); try { return $sr.ReadToEnd() } finally { $sr.Dispose() } } finally { $fs.Dispose() }
    }
    return ''
}

function Limit-Text([string]$Text, [int]$Max, [switch]$Tail) {
    if ($null -eq $Text) { return '' }
    if ($Text.Length -le $Max) { return $Text }
    $cut = $Text.Length - $Max
    if ($Tail) { return "[... $cut characters truncated ...]`n" + $Text.Substring($cut) }
    return $Text.Substring(0, $Max) + "`n[... $cut characters truncated ...]"
}

function Remove-Ansi([string]$Text) {
    if ($null -eq $Text) { return '' }
    return ($Text -replace "\x1b\[[0-9;?]*[A-Za-z]", '')
}

function Write-Log([string]$Message) {
    Write-Host ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
}

function Get-Prop($Object, [string]$Name, $Default = $null) {
    if ($null -ne $Object -and $Object.PSObject.Properties[$Name]) { return $Object.$Name }
    return $Default
}

function ConvertTo-HashtableDeep($Object) {
    if ($null -eq $Object) { return $null }
    if ($Object -is [System.Management.Automation.PSCustomObject]) {
        $h = [ordered]@{}
        foreach ($p in $Object.PSObject.Properties) { $h[$p.Name] = ConvertTo-HashtableDeep $p.Value }
        return $h
    }
    if (($Object -is [System.Collections.IEnumerable]) -and -not ($Object -is [string])) {
        $list = @()
        foreach ($i in $Object) { $list += , (ConvertTo-HashtableDeep $i) }
        return , $list
    }
    return $Object
}

function ConvertTo-NormalPath([string]$Path) {
    return [IO.Path]::GetFullPath($Path.Replace('/', '\')).TrimEnd('\').ToLowerInvariant()
}

function Get-RelativeLoopPath([string]$Path) {
    if ($Path.StartsWith($script:Repo, [StringComparison]::OrdinalIgnoreCase)) {
        return $Path.Substring($script:Repo.Length).TrimStart('\').Replace('\', '/')
    }
    return $Path
}

function Invoke-Native([string]$Exe, [string[]]$Arguments, [string]$WorkingDirectory) {
    # Runs a short native command, capturing stdout and stderr separately (stderr never throws).
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $errFile = [IO.Path]::GetTempFileName()
    try {
        if ($WorkingDirectory) { Push-Location -LiteralPath $WorkingDirectory }
        try {
            $out = & $Exe @Arguments 2> $errFile | ForEach-Object { "$_" }
            $code = $LASTEXITCODE
        } finally { if ($WorkingDirectory) { Pop-Location } }
        $err = (Get-Content -LiteralPath $errFile -ErrorAction SilentlyContinue | ForEach-Object { "$_" }) -join "`n"
    } finally {
        $ErrorActionPreference = $old
        Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue
    }
    if ($null -eq $code) { $code = 0 }
    return [pscustomobject]@{ Code = $code; Out = (($out -join "`n").TrimEnd()); Err = $err.TrimEnd() }
}

function Invoke-Git([string]$Dir, [string[]]$GitArgs, [switch]$Check) {
    $all = @('-c', 'core.quotepath=off', '-c', 'core.safecrlf=false', '-C', $Dir) + $GitArgs
    $r = Invoke-Native 'git' $all $null
    if ($Check -and $r.Code -ne 0) {
        throw ("git {0} failed in {1} (exit {2}): {3} {4}" -f ($GitArgs -join ' '), $Dir, $r.Code, $r.Out, $r.Err)
    }
    return $r
}

function Get-GitLines([string]$Dir, [string[]]$GitArgs) {
    $r = Invoke-Git $Dir $GitArgs -Check
    if (-not $r.Out) { return , @() }
    return , @($r.Out -split "`n" | ForEach-Object { $_.TrimEnd("`r") } | Where-Object { $_ -ne '' })
}

function Get-GitValue([string]$Dir, [string[]]$GitArgs) {
    return (Invoke-Git $Dir $GitArgs -Check).Out.Trim()
}

function Test-GitAncestor([string]$Dir, [string]$Ancestor, [string]$Descendant) {
    return ((Invoke-Git $Dir @('merge-base', '--is-ancestor', $Ancestor, $Descendant)).Code -eq 0)
}

function Stop-ProcessTree([int]$ProcessId) {
    # Kill descendants first (taskkill /T misses children whose parent already exited), then the root.
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $ProcessId" -ErrorAction SilentlyContinue)
    foreach ($c in $children) { Stop-ProcessTree ([int]$c.ProcessId) }
    $null = Invoke-Native 'taskkill.exe' @('/PID', "$ProcessId", '/T', '/F') $null
}

function Register-ChildProcess($Process, [string]$Purpose) {
    # Persisted so that a restarted orchestrator can stop an agent orphaned by a crash before resuming.
    $name = ''
    try { $name = $Process.ProcessName } catch { $name = '' }
    $script:State['child_process'] = [ordered]@{ pid = $Process.Id; name = $name; purpose = $Purpose; started = (Get-Now) }
    Save-State
}

function Clear-ChildProcess {
    $script:State['child_process'] = $null
    Save-State
}

function Stop-OrphanedChild {
    if (-not $script:State.Contains('child_process')) { return }
    $c = $script:State['child_process']
    if (-not $c) { return }
    $p = Get-Process -Id ([int]$c.pid) -ErrorAction SilentlyContinue
    if ($p -and $c.name -and $p.ProcessName -eq $c.name) {
        Stop-ProcessTree ([int]$c.pid)
        Write-Event '-' '' '' "Stopped orphaned child process $($c.pid) ($($c.name), $($c.purpose)) left by a previous run"
    } elseif (-not $p) {
        # The recorded process is gone; its descendants may still be running. Only processes created
        # after the recorded start time are considered, to avoid PID-reuse mistakes.
        $since = [datetime]::Parse([string]$c.started).ToUniversalTime()
        $kids = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $([int]$c.pid)" -ErrorAction SilentlyContinue |
            Where-Object { $_.CreationDate.ToUniversalTime() -ge $since })
        foreach ($k in $kids) {
            Stop-ProcessTree ([int]$k.ProcessId)
            Write-Event '-' '' '' "Stopped orphaned descendant $($k.ProcessId) ($($k.Name)) of $($c.purpose)"
        }
    }
    Clear-ChildProcess
}

# ----------------------------------------------------------------------------------------------
# State, events, active agent
# ----------------------------------------------------------------------------------------------
function New-TaskState {
    return [ordered]@{
        status = 'QUEUED'; phase = ''; round = 1; attempts = 0; round_attempts = 0; infra_errors = 0; transient_failures = 0
        latest_commit_sha = ''; latest_tested_sha = ''; test_exit_code = $null; latest_verdict = ''
        last_execution = ''; started_at = ''; completed_at = ''; last_error = ''; next_action = 'code'
        merge_sha = ''; main_sha_at_review = ''; violations = @(); skip_coding = $false; resume_from = ''
        escalation_report = ''; escalation_reason = ''; worktree = ''
    }
}

function Get-State {
    $s = $null
    if (Test-Path -LiteralPath $script:StateFile) {
        $raw = Read-Utf8 $script:StateFile
        if ($raw.Trim()) { $s = ConvertTo-HashtableDeep ($raw | ConvertFrom-Json) }
    }
    if ($null -eq $s) { $s = [ordered]@{} }
    foreach ($k in @('tasks', 'github', 'agent_commands')) {
        if (-not $s.Contains($k) -or $null -eq $s[$k]) { $s[$k] = [ordered]@{} }
    }
    return $s
}

function Save-State {
    if ($DryRun) { return }
    $script:State['updated_at'] = Get-Now
    $json = $script:State | ConvertTo-Json -Depth 12
    $tmp = "$($script:StateFile).tmp"
    Write-Utf8 $tmp $json
    Move-Item -LiteralPath $tmp -Destination $script:StateFile -Force
}

function Write-Event([string]$Task, [string]$From, [string]$To, [string]$Message) {
    $transition = ''
    if ($From -or $To) { $transition = "[$From -> $To] " }
    Write-Log ("{0} {1}{2}" -f $Task, $transition, $Message)
    if ($DryRun) { return }
    $e = [ordered]@{ ts = (Get-Now); task = $Task; from = $From; to = $To; msg = $Message }
    [IO.File]::AppendAllText($script:EventsFile, (($e | ConvertTo-Json -Compress) + "`n"), $script:Utf8)
}

function Get-TaskState([string]$Id) { return $script:State.tasks[$Id] }

function Set-TaskStatus([string]$Id, [string]$Status, [string]$Message, [string]$NextAction) {
    $ts = Get-TaskState $Id
    $old = $ts.status
    $ts.status = $Status
    if ($NextAction) { $ts.next_action = $NextAction }
    $ts.last_execution = Get-Now
    Save-State
    Write-Event $Id $old $Status $Message
}

function Set-Active([string]$Id, [string]$Phase, [string]$Agent, [string]$Model, $Round) {
    if ($DryRun) { return }
    $a = [ordered]@{ task = $Id; phase = $Phase; agent = $Agent; model = $Model; round = $Round
                     last_activity = (Get-Now); orchestrator_pid = $PID }
    Write-Utf8 $script:ActiveFile ($a | ConvertTo-Json)
}

function Set-Phase($Task, [string]$Phase, [string]$Agent = 'orchestrator', [string]$Model = '-') {
    $ts = Get-TaskState $Task.id
    $ts.phase = $Phase
    $ts.last_execution = Get-Now
    Save-State
    Set-Active $Task.id $Phase $Agent $Model $ts.round
}

function Get-ReportDir([string]$Id) {
    $d = Join-Path $script:ReportsDir $Id
    if (-not $DryRun -and -not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
    return $d
}

function Enter-Lock {
    if (Test-Path -LiteralPath $script:LockFile) {
        $l = $null
        try { $l = (Read-Utf8 $script:LockFile) | ConvertFrom-Json } catch { $l = $null }
        if ($l) {
            $p = Get-Process -Id ([int]$l.pid) -ErrorAction SilentlyContinue
            if ($p -and $p.ProcessName -match 'powershell|pwsh' -and [int]$l.pid -ne $PID) {
                throw "Another orchestrator is already running (PID $($l.pid)). Refusing to start a second one."
            }
        }
    }
    Write-Utf8 $script:LockFile ([ordered]@{ pid = $PID; started = (Get-Now) } | ConvertTo-Json)
    $script:LockHeld = $true
}

function Exit-Lock {
    if ($script:LockHeld) {
        Remove-Item -LiteralPath $script:LockFile -Force -ErrorAction SilentlyContinue
        $script:LockHeld = $false
    }
}

# ----------------------------------------------------------------------------------------------
# Tasks
# ----------------------------------------------------------------------------------------------
function Get-Tasks {
    if (-not (Test-Path -LiteralPath $TasksFile)) { throw "Task queue not found: $TasksFile" }
    $doc = (Read-Utf8 $TasksFile) | ConvertFrom-Json
    if ($doc -is [array]) { return , @($doc) }
    return , @(Get-Prop $doc 'tasks' @())
}

function Get-TaskById([string]$Id) {
    foreach ($t in $script:Tasks) { if ($t.id -eq $Id) { return $t } }
    return $null
}

function Test-TaskQueue {
    # Returns a hashtable id -> reason for tasks that cannot run (schema, missing deps, cycles).
    $invalid = @{}
    $required = @('id', 'branch', 'depends_on', 'allowed_paths', 'acceptance_cmd', 'prompt', 'max_rounds')
    $seen = @{}
    foreach ($t in $script:Tasks) {
        $id = [string](Get-Prop $t 'id' '')
        if (-not $id) { throw 'tasks.json contains a task without an id' }
        if ($seen.ContainsKey($id)) { throw "tasks.json contains duplicate id $id" }
        $seen[$id] = $true
        foreach ($k in $required) {
            if (-not $t.PSObject.Properties[$k]) { $invalid[$id] = "missing required field '$k'" }
        }
        if ($t.PSObject.Properties['branch'] -and $t.branch -ne "task/$id") { $invalid[$id] = "branch must be task/$id" }
        if ($t.PSObject.Properties['allowed_paths'] -and @($t.allowed_paths).Count -eq 0) { $invalid[$id] = 'allowed_paths is empty' }
        if ($t.PSObject.Properties['acceptance_cmd'] -and -not ([string]$t.acceptance_cmd).Trim()) { $invalid[$id] = 'acceptance_cmd is empty' }
    }
    foreach ($t in $script:Tasks) {
        foreach ($d in @(Get-Prop $t 'depends_on' @())) {
            if (-not $seen.ContainsKey([string]$d)) { $invalid[$t.id] = "depends on unknown task '$d'" }
        }
    }
    # Kahn's algorithm: whatever cannot be ordered is in, or downstream of, a dependency cycle.
    $remaining = @{}
    foreach ($t in $script:Tasks) { $remaining[$t.id] = @(Get-Prop $t 'depends_on' @() | Where-Object { $seen.ContainsKey([string]$_) }) }
    $done = @{}
    $progress = $true
    while ($progress) {
        $progress = $false
        foreach ($id in @($remaining.Keys)) {
            $open = @($remaining[$id] | Where-Object { -not $done.ContainsKey([string]$_) })
            if ($open.Count -eq 0) { $done[$id] = $true; $remaining.Remove($id); $progress = $true }
        }
    }
    foreach ($id in $remaining.Keys) { $invalid[$id] = 'circular dependency (task is in or depends on a dependency cycle)' }
    return $invalid
}

function Sync-StateWithTasks {
    foreach ($t in $script:Tasks) {
        if (-not $script:State.tasks.Contains($t.id)) { $script:State.tasks[$t.id] = New-TaskState }
        $ts = $script:State.tasks[$t.id]
        $defaults = New-TaskState
        foreach ($k in $defaults.Keys) { if (-not $ts.Contains($k)) { $ts[$k] = $defaults[$k] } }
    }
    Save-State
}

function Restore-Interrupted {
    foreach ($t in $script:Tasks) {
        $ts = Get-TaskState $t.id
        if ($ts.status -ne 'IN_PROGRESS') { continue }
        $resume = 'QUEUED'
        if ([int]$ts.round -gt 1) { $resume = 'FIX_REQUIRED' }
        $branchHead = (Invoke-Git $script:Repo @('rev-parse', '--verify', '--quiet', "refs/heads/$($t.branch)")).Out.Trim()
        if ($ts.phase -eq 'MERGING') {
            $resume = 'APPROVED'
        } elseif (($ts.phase -eq 'TESTING' -or $ts.phase -eq 'REVIEWING') -and $ts.latest_commit_sha -and $branchHead -eq $ts.latest_commit_sha) {
            $ts.resume_from = 'TEST'
        } else {
            $ts.resume_from = ''
        }
        Set-TaskStatus $t.id $resume "Recovered after interruption during phase '$($ts.phase)'" 'resume'
    }
}

function Test-DependencyMerged([string]$DepId) {
    $d = Get-TaskState $DepId
    if (-not $d -or $d.status -ne 'MERGED' -or -not $d.merge_sha) { return $false }
    return (Test-GitAncestor $script:Repo $d.merge_sha 'main')
}

function Test-DependenciesMerged($Task) {
    foreach ($d in @($Task.depends_on)) { if (-not (Test-DependencyMerged ([string]$d))) { return $false } }
    return $true
}

function Select-NextTask {
    $candidates = $script:Tasks
    if ($TaskId) { $candidates = @($script:Tasks | Where-Object { $_.id -eq $TaskId }) }
    foreach ($t in $candidates) {
        if ((Get-TaskState $t.id).status -eq 'APPROVED') { return $t }
    }
    foreach ($t in $candidates) {
        $s = (Get-TaskState $t.id).status
        if (($s -eq 'QUEUED' -or $s -eq 'FIX_REQUIRED') -and (Test-DependenciesMerged $t)) { return $t }
    }
    return $null
}

function Resolve-BlockedTasks {
    # Escalates tasks whose dependency is escalated (directly or transitively) or whose
    # dependency is marked MERGED but its merge commit is no longer in local main.
    $changed = $true
    while ($changed) {
        $changed = $false
        foreach ($t in $script:Tasks) {
            $ts = Get-TaskState $t.id
            if ($script:TerminalStatuses -contains $ts.status) { continue }
            if ($ts.status -eq 'IN_PROGRESS' -or $ts.status -eq 'APPROVED') { continue }
            foreach ($d in @($t.depends_on)) {
                $ds = Get-TaskState ([string]$d)
                if ($ds.status -eq 'ESCALATED') {
                    Invoke-Escalation $t "Blocked: dependency $d is ESCALATED" "Task $($t.id) cannot start because dependency $d was escalated ($($ds.escalation_reason))."
                    $changed = $true; break
                }
                if ($ds.status -eq 'MERGED' -and -not (Test-DependencyMerged ([string]$d))) {
                    Invoke-Escalation $t "Blocked: merge commit of dependency $d is not in local main" "Dependency $d is recorded as merged at $($ds.merge_sha) but that commit is not an ancestor of local main. Someone rewrote main; manual review needed."
                    $changed = $true; break
                }
            }
        }
    }
}

# ----------------------------------------------------------------------------------------------
# Escalation
# ----------------------------------------------------------------------------------------------
function Invoke-Escalation($Task, [string]$Reason, [string]$Details) {
    $ts = Get-TaskState $Task.id
    $n = $ts.round
    $path = Join-Path $script:EscDir ("{0}-r{1}.md" -f $Task.id, $n)
    $rel = Get-RelativeLoopPath $path
    $body = @"
# Escalation: $($Task.id) (round $n)

| Field | Value |
|---|---|
| Time | $(Get-Now) |
| Task | $($Task.id) - $(Get-Prop $Task 'title' '') |
| Reason | $Reason |
| Status before escalation | $($ts.status) |
| Round / max rounds | $n / $(Get-Prop $Task 'max_rounds' 3) |
| Coding attempts | $($ts.attempts) |
| Latest commit SHA | $($ts.latest_commit_sha) |
| Latest tested SHA | $($ts.latest_tested_sha) |
| Acceptance exit code | $($ts.test_exit_code) |
| Latest verdict | $($ts.latest_verdict) |
| Last error | $($ts.last_error) |
| Worktree | $($ts.worktree) |
| Reports | .agent-loop/reports/$($Task.id)/ |

## Details

$Details

## What the developer should do

1. Read the latest verdict and test log in .agent-loop/reports/$($Task.id)/.
2. Fix the cause (task spec in scripts/tasks.json, environment, or code in the task worktree).
3. To retry, set this task's "status" to "QUEUED" (or "FIX_REQUIRED") and "round" to 1 in .agent-loop/state.json, then restart the orchestrator. The escalated branch is kept; nothing was merged.
"@
    if (-not $DryRun) { Write-Utf8 $path $body }
    $ts.escalation_report = $rel
    $ts.escalation_reason = $Reason
    $ts.completed_at = Get-Now
    Set-TaskStatus $Task.id 'ESCALATED' "Escalated: $Reason ($rel)" 'developer review'
}

# ----------------------------------------------------------------------------------------------
# Worktrees
# ----------------------------------------------------------------------------------------------
function Get-Worktrees {
    $r = Invoke-Git $script:Repo @('worktree', 'list', '--porcelain') -Check
    $list = @()
    $cur = $null
    foreach ($l in ($r.Out -split "`n")) {
        $l = $l.TrimEnd("`r")
        if ($l -like 'worktree *') {
            if ($cur) { $list += , $cur }
            $cur = [ordered]@{ path = (ConvertTo-NormalPath $l.Substring(9)); branch = ''; head = ''; detached = $false }
        } elseif ($cur -and $l -like 'branch *') { $cur.branch = $l.Substring(7) }
        elseif ($cur -and $l -like 'HEAD *') { $cur.head = $l.Substring(5) }
        elseif ($cur -and $l -eq 'detached') { $cur.detached = $true }
    }
    if ($cur) { $list += , $cur }
    return , $list
}

function Get-RegisteredWorktree([string]$Path) {
    $n = ConvertTo-NormalPath $Path
    foreach ($w in (Get-Worktrees)) { if ($w.path -eq $n) { return $w } }
    return $null
}

function Get-WorktreePath([string]$Id) { return (Join-Path $script:Parent "$($script:RepoName)-worktree-$Id") }

function Initialize-Worktree($Task) {
    $wt = Get-WorktreePath $Task.id
    $branch = $Task.branch
    $reg = Get-RegisteredWorktree $wt
    if ($reg) {
        if ($reg.branch -ne "refs/heads/$branch") { throw "WORKTREE: $wt is on '$($reg.branch)', expected refs/heads/$branch" }
        return $wt
    }
    if (Test-Path -LiteralPath $wt) { throw "WORKTREE: $wt exists but is not a registered worktree of this repository; refusing to touch it" }
    $exists = (Invoke-Git $script:Repo @('show-ref', '--verify', '--quiet', "refs/heads/$branch")).Code -eq 0
    if ($exists) {
        foreach ($w in (Get-Worktrees)) {
            if ($w.branch -eq "refs/heads/$branch") { throw "WORKTREE: branch $branch is already checked out at $($w.path)" }
        }
        Invoke-Git $script:Repo @('worktree', 'add', $wt, $branch) -Check | Out-Null
        Write-Event $Task.id '' '' "Reused existing branch $branch in new worktree $wt"
    } else {
        Invoke-Git $script:Repo @('worktree', 'add', '-b', $branch, $wt, 'main') -Check | Out-Null
        Write-Event $Task.id '' '' "Created worktree $wt on new branch $branch from main"
    }
    return $wt
}

function Test-Excluded([string]$Path) {
    $p = $Path.Replace('\', '/')
    foreach ($x in $script:ExcludedPrefixes) { if ($p.StartsWith($x, [StringComparison]::OrdinalIgnoreCase)) { return $true } }
    foreach ($x in $script:ExcludedFiles) { if ($p -ieq $x) { return $true } }
    return $false
}

function Test-Allowed([string]$Path, $Allowed) {
    $p = $Path.Replace('\', '/')
    foreach ($a in @($Allowed)) {
        $x = ([string]$a).Replace('\', '/')
        if ($x.StartsWith('./')) { $x = $x.Substring(2) }
        if (-not $x) { continue }
        if ($x.EndsWith('/')) {
            if ($p.StartsWith($x, [StringComparison]::OrdinalIgnoreCase)) { return $true }
        } else {
            if ($p -ieq $x) { return $true }
            if ($p.StartsWith("$x/", [StringComparison]::OrdinalIgnoreCase)) { return $true }
        }
    }
    return $false
}

function Get-DirtyPaths([string]$Dir) {
    $paths = @()
    foreach ($l in (Get-GitLines $Dir @('status', '--porcelain', '-uall', '--no-renames'))) {
        if ($l.Length -lt 4) { continue }
        $p = $l.Substring(3).Trim('"')
        if (-not (Test-Excluded $p)) { $paths += $p }
    }
    return , $paths
}

function Get-ChangedPaths([string]$Dir, [string]$Base) {
    # Every path that differs from the merge base: committed on the branch, staged, unstaged, untracked.
    $set = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    $sources = @(
        (Get-GitLines $Dir @('diff', '--name-only', '--no-renames', $Base, 'HEAD')),
        (Get-GitLines $Dir @('diff', '--cached', '--name-only', '--no-renames')),
        (Get-GitLines $Dir @('diff', '--name-only', '--no-renames')),
        (Get-GitLines $Dir @('ls-files', '--others', '--exclude-standard'))
    )
    foreach ($src in $sources) {
        foreach ($p in $src) { if ($p -and -not (Test-Excluded $p)) { [void]$set.Add($p.Trim()) } }
    }
    return , @($set)
}

function Sync-Worktree($Task, [string]$Wt) {
    if (Test-GitAncestor $Wt 'main' 'HEAD') { return 'up-to-date' }
    $dirty = Get-DirtyPaths $Wt
    if ($dirty.Count -gt 0) {
        Write-Event $Task.id '' '' "Worktree has $($dirty.Count) uncommitted path(s) from a previous attempt; kept, main sync deferred"
        return 'deferred'
    }
    $r = Invoke-Git $Wt @('merge', '--no-edit', '-m', "Sync $($Task.branch) with main", 'main')
    if ($r.Code -ne 0) {
        Invoke-Git $Wt @('merge', '--abort') | Out-Null
        throw "MERGE_CONFLICT: syncing $($Task.branch) with main failed and was aborted: $($r.Out) $($r.Err)"
    }
    Write-Event $Task.id '' '' "Synchronized $($Task.branch) with main"
    return 'merged'
}

function Get-AddedLinesByFile([string]$DiffText) {
    $result = @{}
    $file = $null
    foreach ($l in ($DiffText -split "`n")) {
        if ($l.StartsWith('+++ ')) {
            $file = $l.Substring(4).Trim()
            if ($file.StartsWith('b/')) { $file = $file.Substring(2) }
            if (-not $result.ContainsKey($file)) { $result[$file] = New-Object System.Collections.ArrayList }
        } elseif ($file -and $l.StartsWith('+')) {
            [void]$result[$file].Add($l.Substring(1))
        }
    }
    return $result
}

function Find-SecretsInDiff([string]$DiffText, [string[]]$Files) {
    $hits = @()
    foreach ($f in $Files) {
        foreach ($pat in $script:ForbiddenFilePatterns) {
            if ($f.Replace('\', '/') -match $pat) { $hits += "$f : forbidden secret-bearing file name"; break }
        }
    }
    $added = Get-AddedLinesByFile $DiffText
    foreach ($f in $added.Keys) {
        foreach ($line in $added[$f]) {
            foreach ($pat in $script:SecretPatterns) {
                if ($line -match $pat) { $hits += "$f : content matches secret pattern '$pat'"; break }
            }
        }
    }
    return , @($hits | Select-Object -Unique)
}

function Move-ToQuarantine($Task, [string]$Wt, [string]$Base, [string[]]$Paths, [int]$Round) {
    # Reverts paths to the merge-base state; copies their current content to the report folder first.
    $q = Join-Path (Get-ReportDir $Task.id) ("r{0}-quarantine" -f $Round)
    foreach ($p in $Paths) {
        $src = Join-Path $Wt $p
        if (Test-Path -LiteralPath $src -PathType Leaf) {
            $dst = Join-Path $q $p
            New-Item -ItemType Directory -Force -Path (Split-Path $dst -Parent) | Out-Null
            Copy-Item -LiteralPath $src -Destination $dst -Force
        }
        $inBase = (Invoke-Git $Wt @('cat-file', '-e', "${Base}:$p")).Code -eq 0
        if ($inBase) {
            Invoke-Git $Wt @('checkout', $Base, '--', $p) -Check | Out-Null
        } else {
            Invoke-Git $Wt @('rm', '-q', '-f', '--cached', '--ignore-unmatch', '--', $p) | Out-Null
            if (Test-Path -LiteralPath $src) { Remove-Item -LiteralPath $src -Force -Recurse }
        }
    }
}

function New-TaskCommit($Task, [string]$Wt, [string[]]$Authorized, [int]$Round, [string]$Base, [ref]$Violations) {
    foreach ($p in $Authorized) { Invoke-Git $Wt @('add', '-A', '--', $p) | Out-Null }
    $staged = Get-GitLines $Wt @('diff', '--cached', '--name-only', '--no-renames')
    $diff = (Invoke-Git $Wt @('diff', '--cached', '-U0', '--no-color', '--no-renames') -Check).Out
    $hits = Find-SecretsInDiff $diff $staged
    if ($hits.Count -gt 0) {
        $bad = @($hits | ForEach-Object { ($_ -split ' : ')[0] } | Select-Object -Unique)
        foreach ($h in $hits) { $Violations.Value += "Secret check: $h (file quarantined and reverted)" }
        Invoke-Git $Wt (@('reset', '-q', '--') + $bad) | Out-Null
        Move-ToQuarantine $Task $Wt $Base $bad $Round
        Write-Event $Task.id '' '' "Secret check blocked $($bad.Count) file(s): $($bad -join ', ')"
    }
    $hasStaged = (Invoke-Git $Wt @('diff', '--cached', '--quiet')).Code -ne 0
    if ($hasStaged) {
        $title = Get-Prop $Task 'title' ''
        Invoke-Git $Wt @('commit', '-q', '-m', "$($Task.id): $title (round $Round)") -Check | Out-Null
    }
    return (Get-GitValue $Wt @('rev-parse', 'HEAD'))
}

function Remove-TaskWorktree($Task) {
    $wt = Get-WorktreePath $Task.id
    if (-not (Get-RegisteredWorktree $wt)) { return }
    $r = Invoke-Git $script:Repo @('worktree', 'remove', $wt)
    if ($r.Code -eq 0) { Write-Event $Task.id '' '' "Removed worktree $wt (branch $($Task.branch) kept)" }
    else { Write-Event $Task.id '' '' "Worktree $wt not removed (not clean); left in place: $($r.Err)" }
}

# ----------------------------------------------------------------------------------------------
# QA sandbox and acceptance tests
# ----------------------------------------------------------------------------------------------
function Initialize-Sandbox([string]$Sha) {
    $sb = $script:SandboxDir
    $marker = Join-Path $sb $script:SandboxMarker
    $reg = Get-RegisteredWorktree $sb
    if (-not $reg) {
        if (Test-Path -LiteralPath $sb) { throw "SANDBOX: $sb exists but is not a registered worktree of this repository; refusing destructive cleanup" }
        Invoke-Git $script:Repo @('worktree', 'add', '--detach', $sb, $Sha) -Check | Out-Null
        Write-Utf8 $marker $script:Repo
        $reg = Get-RegisteredWorktree $sb
    }
    if ((Read-Utf8 $marker).Trim() -ne $script:Repo) { throw "SANDBOX: marker file missing or not owned by this repository in $sb; refusing destructive cleanup" }
    if ($reg.branch) { throw "SANDBOX: $sb is on branch $($reg.branch), expected detached HEAD; refusing destructive cleanup" }
    # Recreate the sandbox for every test run. Reusing it leaves files that git considers unchanged
    # (for example files whose line endings depend on a newly added .gitattributes) as stale copies.
    Invoke-Git $script:Repo @('worktree', 'remove', '--force', $sb) -Check | Out-Null
    Invoke-Git $script:Repo @('worktree', 'prune') | Out-Null
    if (Test-Path -LiteralPath $sb) { throw "SANDBOX: could not delete $sb (files in use?)" }
    Invoke-Git $script:Repo @('worktree', 'add', '--detach', $sb, $Sha) -Check | Out-Null
    Write-Utf8 $marker $script:Repo
    Invoke-Git $sb @('checkout', '--detach', '-f', $Sha) -Check | Out-Null
    Invoke-Git $sb @('reset', '--hard', $Sha) -Check | Out-Null
    Invoke-Git $sb @('clean', '-ffdx', '-e', $script:SandboxMarker) -Check | Out-Null
    $head = Get-GitValue $sb @('rev-parse', 'HEAD')
    if ($head -ne $Sha) { throw "SANDBOX: HEAD is $head after checkout, expected $Sha" }
    return $sb
}

function Invoke-Acceptance($Task, [string]$Sandbox, [string]$Sha, [int]$Round) {
    $rd = Get-ReportDir $Task.id
    $log = Join-Path $rd "r$Round-test.log"
    $o = "$log.stdout.tmp"; $e = "$log.stderr.tmp"
    $timeout = [double](Get-Prop $Task 'acceptance_timeout_minutes' $AcceptanceTimeoutMinutes)
    $cmd = [string]$Task.acceptance_cmd
    $sbEsc = $Sandbox.Replace("'", "''")
    $script = @"
`$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath '$sbEsc'
`$global:LASTEXITCODE = 0
try {
$cmd
} catch { Write-Error `$_; exit 1 }
if (-not `$?) { if (`$LASTEXITCODE) { exit `$LASTEXITCODE } else { exit 1 } }
exit `$LASTEXITCODE
"@
    $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
    $start = Get-Date
    $p = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', $enc) `
        -WorkingDirectory $Sandbox -RedirectStandardOutput $o -RedirectStandardError $e -NoNewWindow -PassThru
    $null = $p.Handle
    Register-ChildProcess $p "acceptance $($Task.id) r$Round"
    $timedOut = $false
    if (-not $p.WaitForExit([int]($timeout * 60000))) { Stop-ProcessTree $p.Id; $timedOut = $true; $code = 124 }
    else { $p.WaitForExit(); $code = $p.ExitCode; if ($null -eq $code) { $code = 1 } }
    Clear-ChildProcess
    $dur = [math]::Round(((Get-Date) - $start).TotalSeconds, 1)
    $stdout = Read-Utf8 $o; $stderr = Read-Utf8 $e
    Remove-Item -LiteralPath $o, $e -Force -ErrorAction SilentlyContinue
    $headAfter = Get-GitValue $Sandbox @('rev-parse', 'HEAD')
    $text = @"
TASK:        $($Task.id)
ROUND:       $Round
SHA TESTED:  $Sha
SANDBOX:     $Sandbox
HEAD AFTER:  $headAfter
COMMAND:     $cmd
STARTED:     $($start.ToString('o'))
DURATION_S:  $dur
TIMED_OUT:   $timedOut (limit $timeout min)
EXIT_CODE:   $code

===== STDOUT =====
$stdout
===== STDERR =====
$stderr
"@
    Write-Utf8 $log $text
    if ($headAfter -ne $Sha) { $code = 1; Write-Event $Task.id '' '' "Acceptance run moved sandbox HEAD to $headAfter; result forced to failure" }
    return [pscustomobject]@{ ExitCode = $code; TimedOut = $timedOut; Seconds = $dur; LogFile = $log; Text = $text }
}

# ----------------------------------------------------------------------------------------------
# Agent invocation
# ----------------------------------------------------------------------------------------------
function Invoke-KiroProcess([string[]]$CliArgs, [string]$PromptFile, [string]$WorkingDirectory, [double]$TimeoutMinutes, [string]$LogBase) {
    $out = "$LogBase.stdout.log"; $err = "$LogBase.stderr.log"
    $start = Get-Date
    $p = Start-Process -FilePath $script:KiroExe -ArgumentList $CliArgs -WorkingDirectory $WorkingDirectory `
        -RedirectStandardInput $PromptFile -RedirectStandardOutput $out -RedirectStandardError $err -NoNewWindow -PassThru
    $null = $p.Handle
    Register-ChildProcess $p "agent $(Split-Path $LogBase -Leaf)"
    $timedOut = $false
    if (-not $p.WaitForExit([int]($TimeoutMinutes * 60000))) { Stop-ProcessTree $p.Id; $timedOut = $true; $code = -1 }
    else { $p.WaitForExit(); $code = $p.ExitCode; if ($null -eq $code) { $code = -1 } }
    Clear-ChildProcess
    $cmdLine = "$script:KiroExe $($CliArgs -join ' ') < $PromptFile"
    return [pscustomobject]@{
        ExitCode = $code; TimedOut = $timedOut; Seconds = [math]::Round(((Get-Date) - $start).TotalSeconds, 1)
        Stdout = (Remove-Ansi (Read-Utf8 $out)); Stderr = (Remove-Ansi (Read-Utf8 $err))
        StdoutFile = $out; StderrFile = $err; Command = $cmdLine
    }
}

function Test-TransientAgentError($Result) {
    # Temporary failures of the Kiro service or the network (never a verdict, never a coding result).
    $t = "$($Result.Stderr)`n$($Result.Stdout)"
    return ($t -match '(?i)dispatch failure|error in the response stream|unknown error occurred|connection (reset|refused|closed)|econnreset|etimedout|temporarily unavailable|service unavailable|rate.?limit|throttl|too many requests|overloaded|\b(502|503|504)\b|network error|socket hang up')
}

function Get-BackoffSeconds([int]$Attempt) {
    $s = $BackoffBaseSeconds * [math]::Pow(2, [math]::Max(0, $Attempt - 1))
    return [int][math]::Min(600, $s)
}

function Invoke-OpusJudge {
    param([string]$PromptFile, [string]$WorkingDirectory, [double]$TimeoutMinutes = 15, [string]$LogBase, [string]$Task = '-', $Round = '-')
    Set-Active $Task 'REVIEWING' 'Agent 1 - Judge' $OpusModel $Round
    $cliArgs = @('chat', '--model', $OpusModel, '--no-interactive', '--trust-all-tools', '--trust-workspace')
    $r = Invoke-KiroProcess $cliArgs $PromptFile $WorkingDirectory $TimeoutMinutes $LogBase
    $script:State.agent_commands['opus_judge'] = "kiro-cli $($cliArgs -join ' ')  (prompt on stdin)"
    Write-Event $Task '' '' ("Judge ({0}) finished: exit {1}, timed out {2}, {3}s" -f $OpusModel, $r.ExitCode, $r.TimedOut, $r.Seconds)
    return $r
}

function Invoke-KiroAuto {
    param([string]$PromptFile, [string]$WorkingDirectory, [double]$TimeoutMinutes = 30, [string]$LogBase, [string]$Task = '-', $Round = '-')
    Set-Active $Task 'CODING' 'Agent 2 - Kiro Auto' $AutoModel $Round
    $cliArgs = @('chat', '--model', $AutoModel, '--v2', '--no-interactive', '--trust-all-tools')
    $r = Invoke-KiroProcess $cliArgs $PromptFile $WorkingDirectory $TimeoutMinutes $LogBase
    $script:State.agent_commands['kiro_auto'] = "kiro-cli $($cliArgs -join ' ')  (prompt on stdin)"
    Write-Event $Task '' '' ("Coder ({0}) finished: exit {1}, timed out {2}, {3}s" -f $AutoModel, $r.ExitCode, $r.TimedOut, $r.Seconds)
    return $r
}

function Test-Preflight {
    $cmd = Get-Command $KiroCli -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "BLOCKER: '$KiroCli' not found on PATH" }
    $script:KiroExe = $cmd.Source
    $v = Invoke-Native $script:KiroExe @('--version') $null
    $m = Invoke-Native $script:KiroExe @('chat', '--list-models') $null
    $models = Remove-Ansi ($m.Out + "`n" + $m.Err)
    foreach ($model in @($OpusModel, $AutoModel)) {
        if ($models -notmatch ("(?m)^\W*" + [regex]::Escape($model) + "\s")) {
            throw "BLOCKER: model '$model' is not listed by '$KiroCli chat --list-models'. Refusing to substitute another model."
        }
    }
    $branch = (Invoke-Git $script:Repo @('symbolic-ref', '--short', 'HEAD')).Out.Trim()
    $script:State.agent_commands['kiro_cli_version'] = $v.Out.Trim()
    $script:State.agent_commands['opus_judge'] = "kiro-cli chat --model $OpusModel --no-interactive --trust-all-tools --trust-workspace  (prompt on stdin)"
    $script:State.agent_commands['kiro_auto'] = "kiro-cli chat --model $AutoModel --v2 --no-interactive --trust-all-tools  (prompt on stdin)"
    Write-Log "Preflight: $($v.Out.Trim()); models '$OpusModel' and '$AutoModel' available; repo branch '$branch'"
    if ($branch -ne 'main') { Write-Log "WARNING: the main repository is on '$branch', not 'main'. Merges wait until main is checked out." }
}

# ----------------------------------------------------------------------------------------------
# Prompts
# ----------------------------------------------------------------------------------------------
function Get-ProjectText { return (Read-Utf8 (Join-Path $script:Repo 'project.txt')) }

function Format-Bullets($Items) {
    $a = @($Items)
    if ($a.Count -eq 0) { return '(none)' }
    return (($a | ForEach-Object { "- $_" }) -join "`n")
}

function New-CoderPrompt($Task, [string]$Wt, [string]$Base, [int]$Round) {
    $ts = Get-TaskState $Task.id
    $files = Limit-Text ((Get-GitLines $Wt @('ls-files')) -join "`n") 20000
    $fix = ''
    $rd = Get-ReportDir $Task.id
    if ($Round -gt 1 -or $ts.skip_coding) {
        $prev = $Round - 1
        if ($prev -lt 1) { $prev = 1 }
        $verdict = Read-Utf8 (Join-Path $rd "r$prev-verdict.md")
        $order = Read-Utf8 (Join-Path $rd "r$prev-fix-order.md")
        $testlog = Limit-Text (Read-Utf8 (Join-Path $rd "r$prev-test.log")) 15000 -Tail
        $diffNow = (Invoke-Git $Wt @('diff', $Base)).Out
        $diffNow = Limit-Text $diffNow 60000
        $fix = @"
## CORRECTION ROUND - the previous round was rejected

Apply the complete FIX ORDER below. Do not ignore the original specification and do not break existing functionality.

### Fix order (Claude Opus 5.5)
$order

### Full previous verdict
$verdict

### Previous acceptance test log (tail)
$testlog

### Orchestrator-detected violations in the previous round
$(Format-Bullets $ts.violations)

### Current diff of this worktree versus the merge base with main
$diffNow
"@
    }
    $deps = Format-Bullets @($Task.depends_on)
    return @"
You are Agent 2 (Kiro Auto), the exclusive CODING agent of a local autonomous orchestrator.
You implement exactly one task in the current working directory, which is an isolated git worktree
of the repository on branch $($Task.branch).

TASK: $($Task.id) - $(Get-Prop $Task 'title' '') (sprint $(Get-Prop $Task 'sprint' '?'))
ROUND: $Round of max $(Get-Prop $Task 'max_rounds' 3)

## Specification (authoritative for this task)
$($Task.prompt)

## Allowed paths (create/edit/delete ONLY these; entries ending with "/" are directories)
$(Format-Bullets @($Task.allowed_paths))

## Acceptance command (run from the repository root; must exit 0)
$($Task.acceptance_cmd)

## Dependencies already merged into main
$deps

## Rules
1. project.txt (repository root) is the single source of truth; docs/CONTRACT.md defines the interfaces. Read the sections relevant to this task before coding. Do not redefine architecture, acceptance criteria or scope.
2. Edit only the allowed paths. The orchestrator compares every changed path with the list; changes outside it are reverted and the round fails. If the task really needs another path, do not touch it: explain it under BLOCKERS.
3. Folder ownership (project.txt section 7, 13, 16) is respected through allowed_paths only: this task's allowed_paths already say which Engineer 1, 2 or 3 folders may be edited. Do not touch anything else.
4. Implement completely. No placeholders or TODO stubs (except evidence placeholders the specification explicitly requires), no fake results, no fabricated measurements.
5. Add or update the tests required by the specification. Tests must genuinely verify the requirement and must not be skipped or trivially passable.
6. Follow the conventions of the existing files. Avoid new dependencies unless the specification requires them.
7. Never write secrets. Use the dev placeholders from docs/CONTRACT.md and .env.example.
8. Do NOT run git commit, merge, rebase, reset, checkout, stash, push, and do not modify .git. The orchestrator commits, tests in a clean sandbox and merges.
9. Run the acceptance command yourself before finishing and fix failures. Stop containers and processes you started.
10. Finish with a short report: "MODIFIED FILES:" (list), "COMMANDS RUN:" (with exit codes), "BLOCKERS:" (or "none").

## Repository files at the start of this round (git ls-files)
$files

$fix

## project.txt (full)
$(Get-ProjectText)
"@
}

function New-JudgePrompt($Task, [string]$Sha, [string]$Base, [string]$MainSha, $Test, [string[]]$Violations, [int]$Round) {
    $rd = Get-ReportDir $Task.id
    $diff = (Invoke-Git $script:Sandbox @('diff', '--no-color', $Base, $Sha)).Out
    if ($diff.Length -gt 150000) {
        $stat = (Invoke-Git $script:Sandbox @('diff', '--stat', $Base, $Sha)).Out
        $diff = "The diff is too large to inline ($($diff.Length) characters). Stat:`n$stat`n`nRun 'git diff $Base $Sha -- <path>' in the working directory to inspect files.`n`nFirst part:`n" + $diff.Substring(0, 100000)
    }
    $prev = ''
    for ($i = 1; $i -lt $Round; $i++) {
        $v = Read-Utf8 (Join-Path $rd "r$i-verdict.md")
        if ($v) { $prev += "### Round $i verdict`n" + (Limit-Text $v 12000) + "`n`n" }
    }
    if (-not $prev) { $prev = '(none, this is the first review)' }
    $testText = Limit-Text $Test.Text 60000 -Tail
    return @"
You are Agent 1 (Claude Opus 5.5), the independent technical architect and JUDGE of a local orchestrator.
Never approve code because the coding agent says it is finished. You run inside a disposable QA sandbox
checked out at the exact implementation SHA $Sha. Do NOT modify files and do NOT commit. Read-only commands
(git show, git diff, git log, reading files) are allowed; you may re-run the acceptance command.

The FIRST line of your answer must be exactly one of:
VERDICT: PASS
VERDICT: FAIL
VERDICT: ESCALATE

Return PASS only if ALL of these hold:
- the acceptance command exited 0 (it exited $($Test.ExitCode));
- every requirement of the task specification is implemented;
- the diff satisfies project.txt and docs/CONTRACT.md;
- there are no unauthorized modifications (see orchestrator facts);
- no critical architecture or security problem remains;
- the tests genuinely verify the requirements (they were written by the coding agent in this task: check they are not trivial, skipped or self-fulfilling);
- no measurement or result is fabricated.
The SHA you approve is $Sha.

If FAIL, use exactly these sections:
VERDICT: FAIL

ROOT_CAUSE:
...

FAILED_REQUIREMENTS:
...

FIX_ORDER:
1. File: <path inside the allowed paths>
   Required change: ...

REQUIRED_TESTS:
...

Return ESCALATE when the requirements contradict project.txt, unauthorized paths would be required, an external
dependency prevents completion, the problem cannot be solved safely without a human, or the task keeps failing for
the same reason. Give the exact reason in a REASON: section.

Judge only this task's scope. Minor style remarks must not cause FAIL.

## Task
- ID: $($Task.id) - $(Get-Prop $Task 'title' '')
- Sprint: $(Get-Prop $Task 'sprint' '?')
- Round: $Round of max $(Get-Prop $Task 'max_rounds' 3)
- Branch: $($Task.branch)
- Dependencies (merged into main): $(@($Task.depends_on) -join ', ')
- Acceptance command: $($Task.acceptance_cmd)

### Allowed paths
$(Format-Bullets @($Task.allowed_paths))

### Specification
$($Task.prompt)

## Orchestrator facts
- Tested SHA: $Sha
- Local main at review time: $MainSha
- Merge base: $Base
- Acceptance exit code: $($Test.ExitCode) (duration $($Test.Seconds) s, timed out: $($Test.TimedOut))
- Violations detected by the orchestrator (already reverted; any violation means this round cannot PASS):
$(Format-Bullets $Violations)

## Diff: git diff $Base $Sha
$diff

## Acceptance test log
$testText

## Previous verdicts for this task
$prev

## project.txt
$(Get-ProjectText)
"@
}

function Get-Verdict([string]$Text) {
    # Preferred: first non-empty line is the verdict. Accepted: exactly one distinct anchored verdict line
    # (kiro-cli may print short progress messages before the final answer). Conflicting verdicts = malformed.
    $lines = @((Remove-Ansi $Text) -split "`r?`n")
    $first = $lines | Where-Object { $_.Trim() -ne '' } | Select-Object -First 1
    if ($first -and $first.Trim() -match '^VERDICT:\s*(PASS|FAIL|ESCALATE)\s*$') { return $Matches[1] }
    $found = @($lines | ForEach-Object { if ($_.Trim() -match '^\**VERDICT:\s*(PASS|FAIL|ESCALATE)\**\s*$') { $Matches[1] } } | Select-Object -Unique)
    if ($found.Count -eq 1) { return $found[0] }
    return $null
}

function Get-VerdictBody([string]$Text, [string]$Verdict) {
    $t = Remove-Ansi $Text
    $idx = $t.IndexOf("VERDICT: $Verdict")
    if ($idx -ge 0) { return $t.Substring($idx) }
    return $t
}

# ----------------------------------------------------------------------------------------------
# Judge with retries
# ----------------------------------------------------------------------------------------------
function Invoke-Judgement($Task, [string]$Sha, [string]$Base, [string]$MainSha, $Test, [string[]]$Violations, [int]$Round) {
    $rd = Get-ReportDir $Task.id
    $promptFile = Join-Path $rd "r$Round-judge-prompt.md"
    Write-Utf8 $promptFile (New-JudgePrompt $Task $Sha $Base $MainSha $Test $Violations $Round)
    $judgeTransient = 0
    for ($a = 1; $a -le (1 + $JudgeRetries); $a++) {
        $r = Invoke-OpusJudge -PromptFile $promptFile -WorkingDirectory $script:Sandbox -TimeoutMinutes $JudgeTimeoutMinutes `
            -LogBase (Join-Path $rd "r$Round-judge-a$a") -Task $Task.id -Round $Round
        $problem = ''
        $verdict = $null
        if ($r.TimedOut) { $problem = 'judge timed out' }
        elseif ($r.ExitCode -ne 0) { $problem = "judge exited with code $($r.ExitCode)" }
        else {
            $verdict = Get-Verdict $r.Stdout
            if (-not $verdict) { $problem = 'judge output has no valid VERDICT line' }
            elseif ($verdict -eq 'FAIL' -and $r.Stdout -notmatch 'FIX_ORDER') { $problem = 'FAIL verdict without FIX_ORDER section'; $verdict = $null }
        }
        $head = (Invoke-Git $script:Repo @('rev-parse', "refs/heads/$($Task.branch)")).Out.Trim()
        if ($head -ne $Sha) { throw "WORKTREE: branch $($Task.branch) moved from $Sha to $head during review" }
        if ($verdict) {
            $body = Get-VerdictBody $r.Stdout $verdict
            Write-Utf8 (Join-Path $rd "r$Round-verdict.md") $body
            return [pscustomobject]@{ Verdict = $verdict; Text = $body; Attempts = $a }
        }
        Write-Event $Task.id '' '' "Judge attempt $a rejected: $problem (never treated as PASS)"
        $ts = Get-TaskState $Task.id
        $ts.last_error = $problem
        Save-State
        if (-not $r.TimedOut -and (Test-TransientAgentError $r)) {
            # Service outage: wait before the next judge attempt and do not use up an attempt.
            $judgeTransient = 1 + [int]$judgeTransient
            if ($judgeTransient -le $MaxTransientRetries) {
                $wait = Get-BackoffSeconds $judgeTransient
                Write-Event $Task.id '' '' "Transient judge service error ($judgeTransient/$MaxTransientRetries); waiting $wait s"
                Start-Sleep -Seconds $wait
                $a--
            }
        }
    }
    return [pscustomobject]@{ Verdict = $null; Text = ''; Attempts = (1 + $JudgeRetries) }
}

# ----------------------------------------------------------------------------------------------
# Task execution
# ----------------------------------------------------------------------------------------------
function Invoke-TaskRound($Task) {
    $id = $Task.id
    $ts = Get-TaskState $id
    $maxRounds = [int](Get-Prop $Task 'max_rounds' 3)
    $statusBefore = $ts.status
    if (-not $ts.started_at) { $ts.started_at = Get-Now }
    $round = [int]$ts.round
    Set-TaskStatus $id 'IN_PROGRESS' "Round $round started" 'coding'
    $rd = Get-ReportDir $id

    $wt = Initialize-Worktree $Task
    $ts.worktree = $wt
    Set-Phase $Task 'SYNC'
    $null = Sync-Worktree $Task $wt
    $base = Get-GitValue $wt @('merge-base', 'main', 'HEAD')
    $violations = @()

    $head = Get-GitValue $wt @('rev-parse', 'HEAD')
    if ($ts.resume_from -eq 'TEST' -and $ts.latest_commit_sha -and $head -eq $ts.latest_commit_sha) {
        $sha = $ts.latest_commit_sha
        $violations = @($ts.violations)
        Write-Event $id '' '' "Resuming at testing for already committed $sha"
    } else {
        if (-not $ts.skip_coding) {
            $ts.attempts = [int]$ts.attempts + 1
            $ts.round_attempts = [int]$ts.round_attempts + 1
            if ([int]$ts.attempts -gt (2 * $maxRounds + 2)) {
                Invoke-Escalation $Task 'Attempt limit reached' "The coding agent was invoked $($ts.attempts) times for this task without reaching PASS."
                return
            }
            Set-Phase $Task 'CODING' 'Agent 2 - Kiro Auto' $AutoModel
            $suffix = ''
            if ([int]$ts.round_attempts -gt 1) { $suffix = "-a$($ts.round_attempts)" }
            $promptFile = Join-Path $rd "r$round-coder-prompt$suffix.md"
            Write-Utf8 $promptFile (New-CoderPrompt $Task $wt $base $round)
            $res = Invoke-KiroAuto -PromptFile $promptFile -WorkingDirectory $wt -TimeoutMinutes ([double](Get-Prop $Task 'coder_timeout_minutes' $CoderTimeoutMinutes)) `
                -LogBase (Join-Path $rd "r$round-coder$suffix") -Task $id -Round $round
            if ($res.TimedOut -or $res.ExitCode -ne 0) {
                $ts.last_error = "Kiro Auto invocation failed (exit $($res.ExitCode), timed out $($res.TimedOut)); see $(Get-RelativeLoopPath $res.StderrFile)"
                if (-not $res.TimedOut -and (Test-TransientAgentError $res)) {
                    # Service outage, not a coding failure: do not consume an attempt, wait and retry.
                    $ts.attempts = [int]$ts.attempts - 1
                    $ts.round_attempts = [int]$ts.round_attempts - 1
                    $ts.transient_failures = [int]$ts.transient_failures + 1
                    if ([int]$ts.transient_failures -gt $MaxTransientRetries) {
                        Invoke-Escalation $Task 'Agent service unavailable for too long' "$($ts.transient_failures) consecutive transient service errors. Last: $($ts.last_error)"
                        return
                    }
                    $wait = Get-BackoffSeconds ([int]$ts.transient_failures)
                    Write-Event $id '' '' "Transient agent service error ($($ts.transient_failures)/$MaxTransientRetries); waiting $wait s, attempt not counted"
                    Save-State
                    Start-Sleep -Seconds $wait
                    Set-TaskStatus $id $statusBefore "Transient service error; retrying coder after backoff" 'retry coding'
                    return
                }
                $ts.transient_failures = 0
                if ([int]$ts.round_attempts -gt $CoderRetries) {
                    Invoke-Escalation $Task 'Coding agent invocation failed repeatedly' $ts.last_error
                } else {
                    Set-TaskStatus $id $statusBefore "Coding invocation failed; will retry. $($ts.last_error)" 'retry coding'
                }
                return
            }
        } else {
            Write-Event $id '' '' 'Re-validation round: no coding, re-testing after main sync'
        }
        $ts.skip_coding = $false
        $ts.transient_failures = 0

        Set-Phase $Task 'ENFORCE'
        $changed = Get-ChangedPaths $wt $base
        $unauth = @($changed | Where-Object { -not (Test-Allowed $_ $Task.allowed_paths) })
        $auth = @($changed | Where-Object { Test-Allowed $_ $Task.allowed_paths })
        if ($unauth.Count -gt 0) {
            $patch = (Invoke-Git $wt (@('diff', $base, '--') + $unauth)).Out
            Write-Utf8 (Join-Path $rd "r$round-unauthorized.patch") $patch
            foreach ($p in $unauth) { $violations += "Unauthorized path modified: $p" }
            Move-ToQuarantine $Task $wt $base $unauth $round
            Write-Event $id '' '' "Allowed-path violation: $($unauth.Count) path(s) reverted and quarantined: $($unauth -join ', ')"
        }

        Set-Phase $Task 'COMMIT'
        $sha = New-TaskCommit $Task $wt $auth $round $base ([ref]$violations)
        $left = Get-DirtyPaths $wt
        if ($left.Count -gt 0) { $violations += "Uncommitted leftovers after commit: $($left -join ', ')" }
        if ($sha -eq $base) { $violations += 'No changes were produced for this task' }
        $ts.latest_commit_sha = $sha
        $ts.violations = $violations
        $ts.round_attempts = 0
        $ts.resume_from = 'TEST'
        Save-State
        Write-Event $id '' '' "Committed $sha on $($Task.branch) ($($auth.Count) authorized path(s))"
    }

    Set-Phase $Task 'TESTING'
    $script:Sandbox = Initialize-Sandbox $sha
    $test = Invoke-Acceptance $Task $script:Sandbox $sha $round
    $ts.latest_tested_sha = $sha
    $ts.test_exit_code = $test.ExitCode
    Save-State
    Write-Event $id '' '' "Acceptance on $sha exited $($test.ExitCode) in $($test.Seconds)s ($(Get-RelativeLoopPath $test.LogFile))"

    Set-Phase $Task 'REVIEWING' 'Agent 1 - Judge' $OpusModel
    $mainSha = Get-GitValue $script:Repo @('rev-parse', 'main')
    $j = Invoke-Judgement $Task $sha $base $mainSha $test $violations $round
    $ts.resume_from = ''
    if (-not $j.Verdict) {
        $ts.latest_verdict = 'INVALID'
        Invoke-Escalation $Task 'Judge failed or returned malformed output after retries' "Last problem: $($ts.last_error). Raw logs: .agent-loop/reports/$id/r$round-judge-a*.log"
        return
    }

    $verdict = $j.Verdict
    $verdictFile = Join-Path $rd "r$round-verdict.md"
    $fixFile = Join-Path $rd "r$round-fix-order.md"
    if ($verdict -eq 'PASS' -and ($test.ExitCode -ne 0 -or $violations.Count -gt 0)) {
        $why = @()
        if ($test.ExitCode -ne 0) { $why += "acceptance command exited $($test.ExitCode)" }
        foreach ($v in $violations) { $why += $v }
        $override = "VERDICT: FAIL`n`nROOT_CAUSE:`nOrchestrator override: the judge returned PASS but merge preconditions are not met.`n`nFAILED_REQUIREMENTS:`n$(Format-Bullets $why)`n`nFIX_ORDER:`n1. File: (see violations / test log)`n   Required change: make the acceptance command exit 0 and keep every change inside allowed_paths.`n`nREQUIRED_TESTS:`n$($Task.acceptance_cmd)`n`n--- Original judge answer ---`n$($j.Text)"
        Write-Utf8 $verdictFile $override
        $j = [pscustomobject]@{ Verdict = 'FAIL'; Text = $override; Attempts = $j.Attempts }
        $verdict = 'FAIL'
        Write-Event $id '' '' "Judge PASS overridden to FAIL: $($why -join '; ')"
    }
    $ts.latest_verdict = $verdict

    switch ($verdict) {
        'PASS' {
            $ts.main_sha_at_review = $mainSha
            Set-TaskStatus $id 'APPROVED' "PASS for $sha (acceptance exit 0)" 'merge'
            Merge-Task $Task
        }
        'FAIL' {
            Write-Utf8 $fixFile $j.Text
            if ($round -ge $maxRounds) {
                Invoke-Escalation $Task "FAIL at round $round of $maxRounds" (Limit-Text $j.Text 8000)
            } else {
                $ts.round = $round + 1
                $ts.round_attempts = 0
                Set-TaskStatus $id 'FIX_REQUIRED' "FAIL in round $round; fix order saved ($(Get-RelativeLoopPath $fixFile))" 'apply fix order'
            }
        }
        'ESCALATE' {
            Invoke-Escalation $Task 'Judge returned ESCALATE' (Limit-Text $j.Text 8000)
        }
    }
}

function Merge-Task($Task) {
    $id = $Task.id
    $ts = Get-TaskState $id
    $sha = $ts.latest_tested_sha
    if (-not $sha -or $sha -ne $ts.latest_commit_sha -or $ts.latest_verdict -ne 'PASS' -or $null -eq $ts.test_exit_code -or [int]$ts.test_exit_code -ne 0) {
        Invoke-Escalation $Task 'Inconsistent approval state' "Refusing to merge: tested=$sha committed=$($ts.latest_commit_sha) verdict=$($ts.latest_verdict) exit=$($ts.test_exit_code)"
        return
    }
    Set-Phase $Task 'MERGING'

    if (Test-GitAncestor $script:Repo $sha 'main') {
        $m = Get-GitLines $script:Repo @('log', '--merges', '--ancestry-path', '--format=%H', "$sha..main")
        $ts.merge_sha = if ($m.Count -gt 0) { $m[$m.Count - 1] } else { Get-GitValue $script:Repo @('rev-parse', 'main') }
        $ts.completed_at = Get-Now
        Set-TaskStatus $id 'MERGED' "Already in main (recovered); merge $($ts.merge_sha)" 'none'
        Remove-TaskWorktree $Task
        return
    }

    $branchHead = (Invoke-Git $script:Repo @('rev-parse', "refs/heads/$($Task.branch)")).Out.Trim()
    if ($branchHead -ne $sha) {
        $ts.skip_coding = $true
        Set-TaskStatus $id 'FIX_REQUIRED' "Branch head $branchHead differs from approved $sha; re-validating" 're-validate'
        return
    }
    $wt = Get-WorktreePath $id
    if (Get-RegisteredWorktree $wt) {
        $dirty = Get-DirtyPaths $wt
        if ($dirty.Count -gt 0) {
            Invoke-Escalation $Task 'Task worktree has uncommitted changes after approval' "Paths: $($dirty -join ', ')"
            return
        }
    }
    $rootBranch = (Invoke-Git $script:Repo @('symbolic-ref', '--short', 'HEAD')).Out.Trim()
    $rootDirty = Get-GitLines $script:Repo @('status', '--porcelain', '--untracked-files=no')
    if ($rootBranch -ne 'main' -or $rootDirty.Count -gt 0) {
        $ts.last_error = "Main repository is on '$rootBranch' with $($rootDirty.Count) modified tracked file(s); merge waits"
        $ts.next_action = 'merge (waiting for clean main checkout)'
        Set-TaskStatus $id 'APPROVED' $ts.last_error 'merge (waiting for clean main checkout)'
        return
    }
    $mainNow = Get-GitValue $script:Repo @('rev-parse', 'main')
    if ($mainNow -ne $ts.main_sha_at_review -and -not (Test-GitAncestor $script:Repo $mainNow $sha)) {
        $ts.skip_coding = $true
        Set-TaskStatus $id 'FIX_REQUIRED' "main moved from $($ts.main_sha_at_review) to $mainNow since review; re-validating" 're-validate'
        return
    }
    $r = Invoke-Git $script:Repo @('merge', '--no-ff', '-m', "Merge $id`: $(Get-Prop $Task 'title' '')", $sha)
    if ($r.Code -ne 0) {
        Invoke-Git $script:Repo @('merge', '--abort') | Out-Null
        Invoke-Escalation $Task 'Merge into main failed and was aborted' "$($r.Out) $($r.Err)"
        return
    }
    if (-not (Test-GitAncestor $script:Repo $sha 'main')) { throw "Merge reported success but $sha is not in main" }
    $ts.merge_sha = Get-GitValue $script:Repo @('rev-parse', 'main')
    $ts.completed_at = Get-Now
    $ts.last_error = ''
    Set-TaskStatus $id 'MERGED' "Merged $sha into main as $($ts.merge_sha)" 'none'
    Remove-TaskWorktree $Task
    Sync-GitHub "after merge of $id"
}

function Invoke-TaskSafely($Task) {
    $ts = Get-TaskState $Task.id
    $before = $ts.status
    try {
        if ($before -eq 'APPROVED') { Merge-Task $Task } else { Invoke-TaskRound $Task }
        $ts.infra_errors = 0
        Save-State
    } catch {
        $msg = $_.Exception.Message
        $ts.last_error = $msg
        Write-Event $Task.id '' '' "Error: $msg"
        if ($msg -like 'MERGE_CONFLICT*' -or $msg -like 'SANDBOX*' -or $msg -like 'WORKTREE*') {
            Invoke-Escalation $Task ($msg.Split(':')[0] + ' problem') $msg
            return
        }
        $ts.infra_errors = [int]$ts.infra_errors + 1
        if ([int]$ts.infra_errors -ge 3) {
            Invoke-Escalation $Task 'Repeated orchestrator/infrastructure errors' $msg
        } else {
            $back = $before
            if ($back -eq 'IN_PROGRESS') { $back = 'QUEUED' }
            if ($ts.phase -eq 'TESTING' -or $ts.phase -eq 'REVIEWING') { $ts.resume_from = 'TEST' }
            Set-TaskStatus $Task.id $back "Recoverable error ($($ts.infra_errors)/3); will retry" 'retry'
        }
    } finally {
        Set-Active '' 'IDLE' '-' '-' '-'
    }
}

# ----------------------------------------------------------------------------------------------
# GitHub
# ----------------------------------------------------------------------------------------------
function Get-SafeRemoteUrl([string]$Url) { return ($Url -replace '://[^@/]+@', '://') }

function Set-RemoteResult([string]$Result) {
    $g = $script:State.github
    $g.last_remote_operation = Get-Now
    $g.last_remote_result = $Result
    Save-State
    Write-Event '-' '' '' "GitHub: $Result"
}

function Update-GitHubStatus {
    $g = $script:State.github
    $gh = Get-Command gh -ErrorAction SilentlyContinue
    if (-not $gh) { $g.auth_status = 'gh CLI not installed'; Save-State; return }
    $a = Invoke-Native 'gh' @('auth', 'status') $null
    $acct = ''
    if (($a.Out + "`n" + $a.Err) -match 'account\s+(\S+)') { $acct = $Matches[1] }
    if ($a.Code -eq 0) { $g.auth_status = "authenticated ($acct)" } else { $g.auth_status = 'not authenticated' }
    $u = Invoke-Git $script:Repo @('remote', 'get-url', 'origin')
    if ($u.Code -eq 0) {
        $g.remote_url = Get-SafeRemoteUrl $u.Out.Trim()
        if ($g.remote_url -match 'github\.com[:/](.+?)(\.git)?$') { $g.repository = $Matches[1] }
    } else { $g.remote_url = ''; $g.repository = '' }
    $g.local_main_sha = (Invoke-Git $script:Repo @('rev-parse', 'main')).Out.Trim()
    if ($g.remote_url) {
        $rm = Invoke-Git $script:Repo @('rev-parse', '--verify', '--quiet', 'refs/remotes/origin/main')
        if ($rm.Code -eq 0) {
            $g.remote_main_sha = $rm.Out.Trim()
            $c = (Invoke-Git $script:Repo @('rev-list', '--left-right', '--count', 'main...origin/main')).Out.Trim() -split '\s+'
            $g.sync_status = "ahead $($c[0]), behind $($c[1])"
        } else { $g.remote_main_sha = ''; $g.sync_status = 'remote main does not exist yet' }
    } else { $g.sync_status = 'no remote configured' }
    Save-State
}

function Initialize-GitHub {
    if ($NoGitHub) { $script:State.github.auth_status = 'disabled (-NoGitHub)'; Save-State; return }
    Update-GitHubStatus
    $g = $script:State.github
    if ($g.auth_status -notlike 'authenticated*') {
        Set-RemoteResult "BLOCKER: GitHub not available ($($g.auth_status)); continuing locally"
        return
    }
    if (-not $g.remote_url) {
        $owner = (Invoke-Native 'gh' @('api', 'user', '--jq', '.login') $null).Out.Trim()
        $full = "$owner/$GitHubRepoName"
        $view = Invoke-Native 'gh' @('repo', 'view', $full, '--json', 'name') $null
        if ($view.Code -eq 0) {
            Invoke-Git $script:Repo @('remote', 'add', 'origin', "https://github.com/$full.git") -Check | Out-Null
            Set-RemoteResult "Reusing existing repository $full as origin"
        } else {
            $c = Invoke-Native 'gh' @('repo', 'create', $GitHubRepoName, '--private', '--source', $script:Repo, '--remote', 'origin') $script:Repo
            if ($c.Code -ne 0) { Set-RemoteResult "BLOCKER: gh repo create failed: $($c.Err)"; return }
            Set-RemoteResult "Created private repository $full"
        }
        Update-GitHubStatus
    }
    Sync-GitHub 'startup synchronization'
}

function Sync-GitHub([string]$Reason) {
    if ($NoGitHub -or $DryRun) { return }
    try {
        $g = $script:State.github
        if (-not $g.remote_url -or $g.auth_status -notlike 'authenticated*') { return }
        $null = Invoke-Git $script:Repo @('fetch', '--quiet', 'origin')
        $rm = Invoke-Git $script:Repo @('rev-parse', '--verify', '--quiet', 'refs/remotes/origin/main')
        $remoteMain = ''
        if ($rm.Code -eq 0) { $remoteMain = $rm.Out.Trim() }
        if ($remoteMain -and -not (Test-GitAncestor $script:Repo $remoteMain 'main')) {
            Set-RemoteResult "BLOCKER ($Reason): origin/main has commits not in local main; not force-pushing"
            Update-GitHubStatus; return
        }
        if ((Read-Utf8 (Join-Path $script:Repo '.gitignore')) -notmatch '(?m)^/?\.agent-loop/?\s*$') {
            Set-RemoteResult "BLOCKER ($Reason): .gitignore does not exclude .agent-loop/; push refused"; return
        }
        $tracked = Get-GitLines $script:Repo @('ls-tree', '-r', '--name-only', 'main')
        $badTracked = @($tracked | Where-Object { $_ -like '.agent-loop/*' })
        $from = $script:EmptyTree
        if ($remoteMain) { $from = $remoteMain }
        $files = Get-GitLines $script:Repo @('diff', '--name-only', '--no-renames', $from, 'main')
        $diff = (Invoke-Git $script:Repo @('diff', '-U0', '--no-color', '--no-renames', $from, 'main') -Check).Out
        $hits = (Find-SecretsInDiff $diff $files) + @($badTracked | ForEach-Object { "$_ : orchestrator state must not be pushed" })
        if ($hits.Count -gt 0) {
            Write-Utf8 (Join-Path $script:LogsDir 'push-blocked.txt') ($hits -join "`n")
            Set-RemoteResult "BLOCKER ($Reason): secret check found $($hits.Count) problem(s); push refused (see .agent-loop/logs/push-blocked.txt)"
            return
        }
        if ($remoteMain -eq (Get-GitValue $script:Repo @('rev-parse', 'main'))) { Update-GitHubStatus; return }
        $p = Invoke-Git $script:Repo @('push', 'origin', 'main')
        if ($p.Code -eq 0) {
            $g.last_successful_push = Get-Now
            Set-RemoteResult "Pushed main ($Reason)"
        } else {
            Set-RemoteResult "Push failed ($Reason): $($p.Err)"
        }
        Update-GitHubStatus
    } catch {
        Write-Event '-' '' '' "GitHub operation error (local state unaffected): $($_.Exception.Message)"
    }
}

# ----------------------------------------------------------------------------------------------
# Dry run and summary
# ----------------------------------------------------------------------------------------------
function Show-DryRun($Task) {
    $ts = Get-TaskState $Task.id
    $wt = Get-WorktreePath $Task.id
    $reg = Get-RegisteredWorktree $wt
    Write-Host ''
    Write-Host "DRY RUN - next task: $($Task.id) $(Get-Prop $Task 'title' '')  (status $($ts.status), round $($ts.round))"
    if ($ts.status -eq 'APPROVED') {
        Write-Host "  1. Merge approved SHA $($ts.latest_tested_sha): git merge --no-ff $($ts.latest_tested_sha)"
        return
    }
    $branchExists = (Invoke-Git $script:Repo @('show-ref', '--verify', '--quiet', "refs/heads/$($Task.branch)")).Code -eq 0
    if ($reg) { Write-Host "  1. Reuse worktree $wt (branch $($Task.branch))" }
    elseif ($branchExists) { Write-Host "  1. git worktree add $wt $($Task.branch)" }
    else { Write-Host "  1. git worktree add -b $($Task.branch) $wt main" }
    Write-Host "  2. Sync branch with main: git merge --no-edit main (abort + escalate on conflict)"
    Write-Host "  3. Coder: kiro-cli chat --model $AutoModel --v2 --no-interactive --trust-all-tools  < .agent-loop/reports/$($Task.id)/r$($ts.round)-coder-prompt.md  (cwd $wt, timeout $CoderTimeoutMinutes min)"
    Write-Host "  4. Allowed paths: $(@($Task.allowed_paths) -join ', ')"
    Write-Host "  5. Commit authorized files on $($Task.branch)"
    Write-Host "  6. QA sandbox $($script:SandboxDir): checkout --detach <sha>; reset --hard; clean -ffdx"
    Write-Host "     Acceptance: $($Task.acceptance_cmd)"
    Write-Host "  7. Judge: kiro-cli chat --model $OpusModel --no-interactive --trust-all-tools --trust-workspace  < r$($ts.round)-judge-prompt.md  (cwd sandbox)"
    Write-Host "  8. PASS + exit 0 -> git merge --no-ff <sha> into main, push origin main; FAIL -> round $([int]$ts.round + 1); ESCALATE -> escalation report"
}

function Get-ShortSha($Sha) {
    $s = [string]$Sha
    if ($s.Length -gt 10) { return $s.Substring(0, 10) }
    return $s
}

function Write-FinalReport {
    $rows = @()
    $counts = @{}
    foreach ($t in $script:Tasks) {
        $ts = Get-TaskState $t.id
        $counts[$ts.status] = 1 + [int]$counts[$ts.status]
        $rows += "| $($t.id) | $($ts.status) | $($ts.round) | $($ts.attempts) | $(Get-ShortSha $ts.latest_tested_sha) | $($ts.test_exit_code) | $($ts.latest_verdict) | $(Get-ShortSha $ts.merge_sha) | $($ts.escalation_report) |"
    }
    $g = $script:State.github
    $report = @"
# Orchestrator report

Generated: $(Get-Now)

| Metric | Value |
|---|---|
| Total tasks | $($script:Tasks.Count) |
| Merged | $([int]$counts['MERGED']) |
| Escalated | $([int]$counts['ESCALATED']) |
| Fix required | $([int]$counts['FIX_REQUIRED']) |
| Queued | $([int]$counts['QUEUED']) |
| In progress / approved | $([int]$counts['IN_PROGRESS'] + [int]$counts['APPROVED']) |
| Local main | $((Invoke-Git $script:Repo @('rev-parse', 'main')).Out.Trim()) |
| GitHub repository | $($g.repository) |
| Remote URL | $($g.remote_url) |
| Remote sync | $($g.sync_status) |
| Last successful push | $($g.last_successful_push) |
| Last remote result | $($g.last_remote_result) |

| Task | Status | Round | Attempts | Tested SHA | Test exit | Verdict | Merge SHA | Escalation report |
|---|---|---|---|---|---|---|---|---|
$($rows -join "`n")
"@
    if (-not $DryRun) { Write-Utf8 (Join-Path $script:LoopDir 'final-report.md') $report }
    Write-Host ''
    Write-Host $report
}

# ----------------------------------------------------------------------------------------------
# Main loop
# ----------------------------------------------------------------------------------------------
function Invoke-Cycle {
    Resolve-BlockedTasks
    $t = Select-NextTask
    if (-not $t) {
        $unfinished = @($script:Tasks | Where-Object { $script:TerminalStatuses -notcontains (Get-TaskState $_.id).status })
        if ($TaskId) {
            $sel = Get-TaskById $TaskId
            $s = Get-TaskState $TaskId
            if ($script:TerminalStatuses -contains $s.status) { return 'done' }
            $missing = @($sel.depends_on | Where-Object { -not (Test-DependencyMerged ([string]$_)) })
            Write-Log "Task $TaskId is not eligible: status $($s.status); dependencies not merged into main: $($missing -join ', ')"
            return 'done'
        }
        if ($unfinished.Count -eq 0) { return 'done' }
        $approvedWaiting = @($unfinished | Where-Object { (Get-TaskState $_.id).status -eq 'APPROVED' })
        if ($approvedWaiting.Count -gt 0) { return 'idle' }
        foreach ($u in $unfinished) {
            $us = Get-TaskState $u.id
            $missing = @($u.depends_on | Where-Object { -not (Test-DependencyMerged ([string]$_)) })
            Invoke-Escalation $u 'Blocked: no runnable path to its dependencies' "Status $($us.status); unmerged dependencies: $($missing -join ', ')"
        }
        return 'worked'
    }
    if ($DryRun) { Show-DryRun $t; return 'done' }
    Invoke-TaskSafely $t
    return 'worked'
}

$exitCode = 0
try {
    if (-not $DryRun) {
        foreach ($d in @($script:LoopDir, $script:ReportsDir, $script:EscDir, $script:LogsDir)) {
            if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
        }
        Enter-Lock
    }
    $script:State = Get-State
    if (-not $DryRun) { Stop-OrphanedChild }
    Test-Preflight
    $script:Tasks = Get-Tasks
    if ($TaskId -and -not (Get-TaskById $TaskId)) { throw "Unknown task id '$TaskId'" }
    $invalid = Test-TaskQueue
    Sync-StateWithTasks
    if (-not $DryRun) { Restore-Interrupted }
    foreach ($id in $invalid.Keys) {
        $ts = Get-TaskState $id
        if ($script:TerminalStatuses -notcontains $ts.status) { Invoke-Escalation (Get-TaskById $id) "Invalid task definition: $($invalid[$id])" $invalid[$id] }
    }
    if ($DryRun) {
        Write-Log "DRY RUN: no files, state or git refs will be modified. GitHub: would check 'gh auth status', create/reuse '$GitHubRepoName' and push main after secret checks."
    } else {
        Initialize-GitHub
    }
    while ($true) {
        $r = Invoke-Cycle
        if ($r -eq 'done' -or $Once) { break }
        if ($r -eq 'idle') { Start-Sleep -Seconds $PollIntervalSeconds }
    }
    Write-FinalReport
} catch {
    Write-Log "FATAL: $($_.Exception.Message)"
    if (-not $DryRun -and $script:EventsFile -and (Test-Path -LiteralPath $script:LoopDir)) { Write-Event '-' '' '' "FATAL: $($_.Exception.Message)" }
    $exitCode = 1
} finally {
    if (-not $DryRun) { Set-Active '' 'STOPPED' '-' '-' '-' }
    Exit-Lock
}
exit $exitCode
