<#
.SYNOPSIS
  ChronosML local Compose helper (start, status, logs, stop, reset).
.DESCRIPTION
  Windows PowerShell 5.1 compatible. Runs from the repository root whatever the current directory.
  -DryRun prints the exact docker command lines and exits 0 without running them.
  reset deletes all data volumes, so it requires -Force.
.EXAMPLE
  .\infrastructure\scripts\compose.ps1 -Action up -Stubs -Ui
  .\infrastructure\scripts\compose.ps1 -Action reset -Force -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('up', 'status', 'logs', 'down', 'reset')]
    [string]$Action,

    [switch]$Stubs,
    [switch]$Ui,
    [string]$Service = '',
    [switch]$DryRun,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $RepoRoot

# reset is destructive: check before anything else.
if ($Action -eq 'reset' -and -not $Force) {
    Write-Warning 'reset runs "down -v --remove-orphans" and permanently deletes the data volumes (PostgreSQL, Redpanda, MinIO, VictoriaMetrics, Grafana). Re-run with -Force to confirm.'
    exit 1
}

if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot '.env'))) {
    if ($DryRun) {
        Write-Host 'Note: .env not found (ignored with -DryRun). Create it with: Copy-Item .env.example .env'
    }
    else {
        Write-Host 'Error: .env not found. Copy the example file first: Copy-Item .env.example .env'
        exit 1
    }
}

# Global options shared by every docker compose call.
$baseArgs = @('compose', '-f', 'docker-compose.yml')
if ($Stubs) { $baseArgs += @('-f', 'infrastructure/stubs/compose.stubs.yml') }
if ($Ui) { $baseArgs += @('--profile', 'ui') }

function Add-Service([string[]]$cmd) {
    if ($Service) { return ($cmd + $Service) }
    return $cmd
}

$commands = @()
switch ($Action) {
    'up' { $commands += , (Add-Service (@('up', '-d', '--wait'))) }
    'status' { $commands += , (Add-Service (@('ps'))) }
    'logs' { $commands += , (Add-Service (@('logs', '--tail', '200'))) }
    'down' { $commands += , @('down') }
    'reset' {
        $commands += , @('down', '-v', '--remove-orphans')
        $commands += , (Add-Service (@('up', '-d', '--wait')))
    }
}

foreach ($c in $commands) {
    $dockerArgs = $baseArgs + $c
    $line = 'docker ' + ($dockerArgs -join ' ')
    if ($DryRun) {
        Write-Host $line
        continue
    }
    Write-Host ('> ' + $line)
    & docker @dockerArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host ('Error: command failed with exit code ' + $LASTEXITCODE)
        exit $LASTEXITCODE
    }
}
exit 0
