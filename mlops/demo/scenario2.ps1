<#
.SYNOPSIS
  Run the ChronosML scenario 2 demo: drift detection, retraining, evaluation and gated promotion (SYNTHETIC data).
.DESCRIPTION
  Windows PowerShell 5.1 compatible wrapper of mlops/demo/scenario2.py. Runs from the repository root whatever
  the current directory. The Python script needs only the standard library and Docker; the ML code runs in the
  runner image (mlops/runner/Dockerfile).
  -Mode local  sqlite MLflow, ephemeral Prefect and a pinned VictoriaMetrics container (VM_URL for the approval).
  -Mode stack  the Compose services MLflow, Prefect and VictoriaMetrics:
               docker compose --profile ui up -d --wait mlflow prefect victoriametrics
  -DryRun prints the command of this wrapper and then the Docker commands the script would run. It runs nothing.
  The evidence goes to reports/scenarios/SC2-YYYYMMDD-NN/ (reports/ is gitignored). Exit code: 0 the expected-output
  check passed, 1 it failed, 2 usage or tooling error.
  Set CHRONOSML_PYTHON to the Python interpreter to use (default: python, python3 or py -3).
.EXAMPLE
  .\mlops\demo\scenario2.ps1 -Mode local
  .\mlops\demo\scenario2.ps1 -Mode stack -DryRun
  .\mlops\demo\scenario2.ps1 -Mode local -Image chronosml-demo/runner:local -Id SC2-20261219-01
#>
[CmdletBinding()]
param(
    [ValidateSet('local', 'stack')]
    [string]$Mode = 'local',

    [switch]$DryRun,
    [string]$Image = '',
    [string]$OutputDir = '',
    [string]$Id = '',
    [ValidateSet('demo', 'repo')]
    [string]$Params = 'demo',
    [int]$Rows = 0,
    [int]$SeasonalRows = 0,
    [int]$CurrentRows = 0,
    [switch]$KeepWork
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $RepoRoot

$scriptArgs = @('mlops/demo/scenario2.py', '--mode', $Mode, '--params', $Params)
if ($Image) { $scriptArgs += @('--image', $Image) }
if ($OutputDir) { $scriptArgs += @('--output-dir', $OutputDir) }
if ($Id) { $scriptArgs += @('--id', $Id) }
if ($Rows -gt 0) { $scriptArgs += @('--rows', [string]$Rows) }
if ($SeasonalRows -gt 0) { $scriptArgs += @('--seasonal-rows', [string]$SeasonalRows) }
if ($CurrentRows -gt 0) { $scriptArgs += @('--current-rows', [string]$CurrentRows) }
if ($KeepWork) { $scriptArgs += '--keep-work' }
if ($DryRun) { $scriptArgs += '--dry-run' }

# Interpreter: CHRONOSML_PYTHON, else python, python3, py -3.
$python = @()
if ($env:CHRONOSML_PYTHON) {
    $python = @($env:CHRONOSML_PYTHON)
}
else {
    foreach ($candidate in @('python', 'python3')) {
        if (Get-Command $candidate -ErrorAction SilentlyContinue) {
            $python = @($candidate)
            break
        }
    }
    if ($python.Count -eq 0 -and (Get-Command 'py' -ErrorAction SilentlyContinue)) {
        $python = @('py', '-3')
    }
}
if ($python.Count -eq 0) {
    Write-Host 'Error: Python 3 not found. Install it or set CHRONOSML_PYTHON.'
    exit 2
}

$display = @($python) + @($scriptArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } })
$line = $display -join ' '
if ($DryRun) {
    Write-Host ('# from the repository root: ' + $line)
}
else {
    Write-Host ('> ' + $line)
}

$exe = $python[0]
$exeArgs = @($python | Select-Object -Skip 1) + $scriptArgs
& $exe @exeArgs
exit $LASTEXITCODE
