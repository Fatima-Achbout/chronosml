<#
.SYNOPSIS
  Run the ChronosML final security audit (SYNTHETIC demo repository) and write reports/security-audit/AUDIT-YYYYMMDD-NN/.
.DESCRIPTION
  Windows PowerShell 5.1 compatible wrapper of security/audit/run_audit.py. Runs from the repository root whatever
  the current directory. The Python script needs only the standard library and Docker; the gates run through
  infrastructure/ci/run-gate.sh in their images.
  -Quick runs semgrep, secrets, the dependency pin check and modelscan only.
  -DryRun prints the command of this wrapper and the plan of the script. It runs nothing.
  The summary.json and SECURITY_REPORT.md are generated from the actual tool outputs (reports/ is gitignored).
  Exit code: 0 verdict PASS or PASS_WITH_PENDING, 1 verdict FAIL, 2 usage or tooling error.
  Set CHRONOSML_PYTHON to the Python interpreter to use (default: python, python3 or py -3).
.EXAMPLE
  .\security\audit\run_audit.ps1 -Quick
  .\security\audit\run_audit.ps1 -ModelDir C:\models\champion
  .\security\audit\run_audit.ps1 -VerifyImage 'registry.local/app@sha256:<digest>' -CosignPublicKey cosign.pub
#>
[CmdletBinding()]
param(
    [switch]$Quick,
    [switch]$DryRun,
    [string]$Only = '',
    [string]$OutputDir = '',
    [string]$Id = '',
    [string[]]$ModelDir = @(),
    [string[]]$VerifyImage = @(),
    [string[]]$VerifyModel = @(),
    [string]$CosignPublicKey = '',
    [string]$ProvenanceRoot = '',
    [switch]$KeepWork
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $RepoRoot

$scriptArgs = @('security/audit/run_audit.py')
if ($Quick) { $scriptArgs += '--quick' }
if ($Only) { $scriptArgs += @('--only', $Only) }
if ($OutputDir) { $scriptArgs += @('--output-dir', $OutputDir) }
if ($Id) { $scriptArgs += @('--id', $Id) }
foreach ($item in $ModelDir) { $scriptArgs += @('--model-dir', $item) }
foreach ($item in $VerifyImage) { $scriptArgs += @('--verify-image', $item) }
foreach ($item in $VerifyModel) { $scriptArgs += @('--verify-model', $item) }
if ($CosignPublicKey) { $scriptArgs += @('--cosign-public-key', $CosignPublicKey) }
if ($ProvenanceRoot) { $scriptArgs += @('--provenance-root', $ProvenanceRoot) }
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
