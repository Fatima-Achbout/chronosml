<#
.SYNOPSIS
  Live dashboard for scripts/orchestrator.ps1. Reads .agent-loop/ only (plus read-only git queries).
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\monitor.ps1
  powershell -ExecutionPolicy Bypass -File scripts\monitor.ps1 -Once
#>
[CmdletBinding()]
param(
    [switch]$Once,
    [int]$RefreshSeconds = 15,
    [string]$RepoRoot
)

$ErrorActionPreference = 'Continue'
if (-not $RepoRoot) { $RepoRoot = Join-Path $PSScriptRoot '..' }
$Repo = (Resolve-Path -LiteralPath $RepoRoot).Path.TrimEnd('\')
$Loop = Join-Path $Repo '.agent-loop'
$TasksFile = Join-Path $Repo 'scripts\tasks.json'

function Read-Json([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    try { return ([IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json) } catch { return $null }
}

function Get-P($o, [string]$n) { if ($null -ne $o -and $o.PSObject.Properties[$n]) { return $o.$n } return $null }

function Short([string]$s, [int]$n) {
    if ($null -eq $s) { return '' }
    if ($s.Length -le $n) { return $s }
    return $s.Substring(0, $n - 1) + '~'
}

function Show-Dashboard {
    $state = Read-Json (Join-Path $Loop 'state.json')
    $tasksDoc = Read-Json $TasksFile
    $tasks = @()
    if ($tasksDoc) { $tasks = @(Get-P $tasksDoc 'tasks') }
    $out = New-Object System.Collections.Generic.List[string]
    $out.Add("AUTONOMOUS PROJECT EXECUTION        $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')   repo: $Repo")
    $out.Add('')
    if (-not $state) {
        $out.Add('No state yet (.agent-loop/state.json missing). Start scripts\orchestrator.ps1.')
        return $out
    }
    $ts = Get-P $state 'tasks'
    $counts = @{}
    foreach ($t in $tasks) {
        $s = Get-P (Get-P $ts $t.id) 'status'
        if (-not $s) { $s = 'QUEUED' }
        $counts[$s] = 1 + [int]$counts[$s]
    }
    $total = $tasks.Count
    $merged = [int]$counts['MERGED']; $esc = [int]$counts['ESCALATED']
    $out.Add(("MERGED:       {0} / {1}" -f $merged, $total))
    $out.Add(("ESCALATED:    {0}" -f $esc))
    $out.Add(("IN PROGRESS:  {0}" -f ([int]$counts['IN_PROGRESS'] + [int]$counts['APPROVED'])))
    $out.Add(("FIX REQUIRED: {0}" -f [int]$counts['FIX_REQUIRED']))
    $out.Add(("QUEUED:       {0}" -f [int]$counts['QUEUED']))
    $out.Add(("REMAINING:    {0}" -f ($total - $merged - $esc)))
    $out.Add('')

    $a = Read-Json (Join-Path $Loop 'active.json')
    $out.Add('ACTIVE AGENT')
    if ($a) {
        $out.Add(("  Task: {0}   Phase: {1}   Agent: {2}   Model: {3}   Round: {4}   Last activity: {5}" -f `
            (Get-P $a 'task'), (Get-P $a 'phase'), (Get-P $a 'agent'), (Get-P $a 'model'), (Get-P $a 'round'), (Get-P $a 'last_activity')))
    } else { $out.Add('  (none)') }
    $out.Add('')

    $fmt = '{0,-7} | {1,-5} | {2,-10} | {3,-9} | {4,-8} | {5,-12} | {6}'
    $out.Add(($fmt -f 'TASK ID', 'ROUND', 'SHA', 'TEST EXIT', 'VERDICT', 'STATUS', 'NEXT ACTION'))
    $out.Add(('-' * 100))
    foreach ($t in $tasks) {
        $x = Get-P $ts $t.id
        $status = Get-P $x 'status'; if (-not $status) { $status = 'QUEUED' }
        $sha = [string](Get-P $x 'latest_commit_sha')
        $out.Add(($fmt -f $t.id, (Get-P $x 'round'), (Short $sha 10), (Get-P $x 'test_exit_code'), (Get-P $x 'latest_verdict'), $status, (Short ([string](Get-P $x 'next_action')) 45)))
    }
    $out.Add('')

    $out.Add('RECENT EVENTS')
    $ev = Join-Path $Loop 'events.log'
    if (Test-Path -LiteralPath $ev) {
        $lines = @(Get-Content -LiteralPath $ev -Tail 10 -Encoding UTF8)
        foreach ($l in $lines) {
            try { $e = $l | ConvertFrom-Json } catch { continue }
            $tr = ''
            if ($e.from -or $e.to) { $tr = "$($e.from) -> $($e.to)" }
            $time = ([string]$e.ts); if ($time.Length -ge 19) { $time = $time.Substring(0, 19).Replace('T', ' ') }
            $out.Add(("  {0}  {1,-7} {2,-28} {3}" -f $time, $e.task, $tr, (Short ([string]$e.msg) 110)))
        }
    } else { $out.Add('  (no events)') }
    $out.Add('')

    $out.Add('ESCALATIONS')
    $any = $false
    foreach ($t in $tasks) {
        $x = Get-P $ts $t.id
        if ((Get-P $x 'status') -eq 'ESCALATED') {
            $any = $true
            $out.Add(("  {0}  round {1}  {2}  -> {3}" -f $t.id, (Get-P $x 'round'), (Short ([string](Get-P $x 'escalation_reason')) 70), (Get-P $x 'escalation_report')))
        }
    }
    if (-not $any) { $out.Add('  (none)') }
    $out.Add('')

    $g = Get-P $state 'github'
    $localMain = (& git -C $Repo rev-parse --short main 2>$null)
    $out.Add('GITHUB STATUS')
    $out.Add(("  Repository: {0}   Remote: {1}" -f (Get-P $g 'repository'), (Get-P $g 'remote_url')))
    $out.Add(("  Auth: {0}   Last successful push: {1}" -f (Get-P $g 'auth_status'), (Get-P $g 'last_successful_push')))
    $out.Add(("  Local main: {0}   Remote sync: {1}" -f $localMain, (Get-P $g 'sync_status')))
    $out.Add(("  Last remote operation: {0}  {1}" -f (Get-P $g 'last_remote_operation'), (Short ([string](Get-P $g 'last_remote_result')) 90)))
    return $out
}

while ($true) {
    $lines = Show-Dashboard
    if (-not $Once) { Clear-Host }
    $lines | ForEach-Object { Write-Host $_ }
    if ($Once) { break }
    Start-Sleep -Seconds $RefreshSeconds
}
