<#
.SYNOPSIS
  ChronosML local Compose helper (init, start, status, logs, stop, reset).
.DESCRIPTION
  Windows PowerShell 5.1 compatible. Runs from the repository root whatever the current directory.
  -DryRun prints the exact docker command lines and exits 0 without running them.
  reset deletes all data volumes, so it requires -Force.
  init prepares the REAL stack (no stubs): it generates the SYNTHETIC data/creditcard.csv when missing and copies -ModelDir
  (default tests/fixtures/model, a model artifact folder) into the Docker volume chronosml_models with a pinned image.
.EXAMPLE
  .\infrastructure\scripts\compose.ps1 -Action up -Stubs -Ui
  .\infrastructure\scripts\compose.ps1 -Action reset -Force -DryRun
  .\infrastructure\scripts\compose.ps1 -Action init -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('init', 'up', 'status', 'logs', 'down', 'reset')]
    [string]$Action,

    [switch]$Stubs,
    [switch]$Ui,
    [string]$Service = '',
    [string]$ModelDir = 'tests/fixtures/model',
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

# init: real stack preparation. It does not need .env and never touches compose files.
if ($Action -eq 'init') {
    # Pinned like PINNED_IMAGES['python'] in tests/_lib/tools.py.
    $seedImage = 'python:3.12-slim-bookworm'
    $volume = 'chronosml_models'
    $csv = Join-Path $RepoRoot 'data/creditcard.csv'
    $modelPath = if ([System.IO.Path]::IsPathRooted($ModelDir)) { $ModelDir } else { Join-Path $RepoRoot $ModelDir }
    if (-not $DryRun -and -not (Test-Path -LiteralPath $modelPath -PathType Container)) {
        Write-Host ('Error: model directory not found: ' + $ModelDir)
        exit 1
    }
    $seedPy = "import shutil; shutil.copytree('/seed', '/models', dirs_exist_ok=True); print('model seeded')"
    $mount = ($modelPath -replace '\\', '/') + ':/seed:ro'
    $initCommands = @()
    if (Test-Path -LiteralPath $csv) {
        Write-Host 'Note: data/creditcard.csv exists, dataset generation skipped.'
    }
    else {
        $initCommands += , @('python', 'data/generate_dataset.py')
    }
    $initCommands += , @('docker', 'run', '--rm', '-v', ($volume + ':/models'), '-v', $mount, $seedImage, 'python', '-c', $seedPy)
    foreach ($c in $initCommands) {
        $quoted = $c | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
        $line = $quoted -join ' '
        if ($DryRun) {
            Write-Host $line
            continue
        }
        Write-Host ('> ' + $line)
        $exe = $c[0]
        $exeArgs = @($c | Select-Object -Skip 1)
        & $exe @exeArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Host ('Error: command failed with exit code ' + $LASTEXITCODE)
            exit $LASTEXITCODE
        }
    }
    exit 0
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
