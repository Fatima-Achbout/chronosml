<#
.SYNOPSIS
  ChronosML resettable demonstration environment (reset, seed, status, urls).
.DESCRIPTION
  Windows PowerShell 5.1 compatible. Runs from the repository root whatever the current directory.
  -Target compose: Docker Compose stack. -Target kind: local Kind cluster with ArgoCD.
  reset deletes data (Compose volumes, or the whole cluster), so it requires -Force.
  Every step prints a line starting with an ISO 8601 UTC timestamp, to paste into the evidence log.
  -DryRun prints the exact command lines and exits 0 without running them.
  Reuses compose.ps1 and kind.ps1. See docs/runbooks/demo.md.
  Scenario and measurement actions call the delivered Engineer 2 and 3 scripts (SYNTHETIC data, evidence under reports/):
    scenario1  security/scenarios/scenario1.ps1 (poisoned data blocked)       -ScenarioMode local|stack
    scenario2  mlops/demo/scenario2.ps1 (drift, retraining, gated promotion)  -ScenarioMode local|stack
    scenario3  mlops/demo/scenario3_forecast.py (forecast lead time before the spike)
    audit      security/audit/run_audit.ps1 (final audit; -Quick for the short set)
    perf       application/perf/measure_inference.py and measure_e2e.py (real Compose stack)
  They need no -Force and delete nothing. -DryRun prints the commands and runs nothing.
.EXAMPLE
  .\infrastructure\scripts\demo.ps1 -Target compose -Action reset -Stubs -Force
  .\infrastructure\scripts\demo.ps1 -Target kind -Action reset -Force -DryRun
  .\infrastructure\scripts\demo.ps1 -Target kind -Action status
  .\infrastructure\scripts\demo.ps1 -Target compose -Action scenario1 -ScenarioMode local -DryRun
  .\infrastructure\scripts\demo.ps1 -Target compose -Action audit -Quick -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('compose', 'kind')]
    [string]$Target,

    [Parameter(Mandatory = $true)]
    [ValidateSet('reset', 'seed', 'status', 'urls', 'scenario1', 'scenario2', 'scenario3', 'audit', 'perf')]
    [string]$Action,

    [ValidateSet('local', 'stack')]
    [string]$ScenarioMode = 'local',

    [switch]$Quick,
    [switch]$Stubs,
    [switch]$UseTerraform,
    [switch]$DryRun,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $RepoRoot

$ComposeScript = Join-Path $PSScriptRoot 'compose.ps1'
$KindScript = Join-Path $PSScriptRoot 'kind.ps1'
$Scenario1Script = Join-Path $RepoRoot 'security\scenarios\scenario1.ps1'
$Scenario2Script = Join-Path $RepoRoot 'mlops\demo\scenario2.ps1'
$AuditScript = Join-Path $RepoRoot 'security\audit\run_audit.ps1'
$KubeContext = 'kind-chronosml'
$SampleEventsDir = 'tests/fixtures/events'
$SampleEventsFile = '/events/sample.jsonl'
$TerraformDir = 'infrastructure/terraform'
$AppTimeoutSeconds = 900

function Write-Step([string]$Message) {
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    Write-Host ($ts + ' [demo] ' + $Message)
}

function Fail([string]$Message, [int]$Code) {
    Write-Step ('ERROR ' + $Message)
    exit $Code
}

# Runs (or prints with -DryRun) one command given as an array: executable first, then its arguments.
function Invoke-Cmd([string[]]$Cmd) {
    $line = $Cmd -join ' '
    if ($DryRun) {
        Write-Host $line
        return
    }
    if (-not (Get-Command $Cmd[0] -ErrorAction SilentlyContinue)) {
        Fail ("'" + $Cmd[0] + "' not found on PATH. See docs/runbooks/demo.md (Prerequisites).") 1
    }
    Write-Host ('> ' + $line)
    $rest = @()
    if ($Cmd.Count -gt 1) { $rest = $Cmd[1..($Cmd.Count - 1)] }
    & $Cmd[0] @rest
    if ($LASTEXITCODE -ne 0) {
        Fail ('command failed with exit code ' + $LASTEXITCODE + ': ' + $line) $LASTEXITCODE
    }
}

# Runs a sibling helper script in the same shell; stops the demo script when it fails.
function Invoke-Helper([string]$Script, [hashtable]$Splat) {
    & $Script @Splat
    if ($LASTEXITCODE -ne 0) {
        Fail ((Split-Path $Script -Leaf) + ' failed with exit code ' + $LASTEXITCODE) $LASTEXITCODE
    }
}

function Get-ComposeBase {
    $base = @('docker', 'compose', '-f', 'docker-compose.yml')
    if ($Stubs) { $base += @('-f', 'infrastructure/stubs/compose.stubs.yml') }
    $base += @('--profile', 'ui')
    return $base
}

function Show-ComposeUrls {
    Write-Step 'URLs (all bound to 127.0.0.1)'
    Write-Host '  Web console      http://127.0.0.1:8080   (start here, no login)'
    Write-Host '  Grafana          http://127.0.0.1:3000   (admin password: GRAFANA_ADMIN_PASSWORD from .env)'
    Write-Host '  MLflow           http://127.0.0.1:5000'
    Write-Host '  Prefect          http://127.0.0.1:4200'
    Write-Host '  MinIO console    http://127.0.0.1:9001   (credentials: MINIO_ROOT_USER / MINIO_ROOT_PASSWORD from .env)'
    Write-Host '  vmalert          http://127.0.0.1:8880'
}

function Show-KindUrls {
    Write-Step ('Port-forward commands (run each in its own terminal, stop with Ctrl+C), then open the http://127.0.0.1 URL')
    Write-Host ('  kubectl --context ' + $KubeContext + ' port-forward -n chronosml-app svc/console 8080:8080      # http://127.0.0.1:8080')
    Write-Host ('  kubectl --context ' + $KubeContext + ' port-forward -n chronosml-obs svc/grafana 3000:3000      # http://127.0.0.1:3000')
    Write-Host ('  kubectl --context ' + $KubeContext + ' port-forward -n chronosml-mlops svc/mlflow 5000:5000      # http://127.0.0.1:5000')
    Write-Host ('  kubectl --context ' + $KubeContext + ' port-forward -n chronosml-mlops svc/prefect 4200:4200     # http://127.0.0.1:4200')
    Write-Host ('  kubectl --context ' + $KubeContext + ' port-forward -n chronosml-data svc/minio 9001:9001        # http://127.0.0.1:9001')
    Write-Host ('  kubectl --context ' + $KubeContext + ' port-forward -n chronosml-obs svc/vmalert 8880:8880       # http://127.0.0.1:8880')
}

function Invoke-ComposeSeed {
    Write-Step 'seed: replay the committed sample events once through the producer'
    $mount = ($RepoRoot -replace '\\', '/') + '/' + $SampleEventsDir + ':/events:ro'
    $cmd = (Get-ComposeBase) + @('run', '--rm', '--no-deps', '-T', '-v', $mount, 'producer', '--from-jsonl', $SampleEventsFile)
    Invoke-Cmd $cmd
}

function Invoke-ComposeReset {
    if (-not $Force) {
        Write-Warning 'reset permanently deletes the Compose data volumes (PostgreSQL, Redpanda, MinIO, VictoriaMetrics, Grafana). Re-run with -Force to confirm.'
        exit 1
    }
    Write-Step 'reset: delete the stack and its volumes, then start it with the ui profile'
    $helper = @{ Action = 'reset'; Ui = $true; Force = $true; Stubs = [bool]$Stubs; DryRun = [bool]$DryRun }
    Invoke-Helper $ComposeScript $helper
    Write-Step 'wait: all services healthy'
    Invoke-Cmd ((Get-ComposeBase) + @('up', '-d', '--wait'))
    if ($Stubs) {
        Invoke-ComposeSeed
    }
    else {
        Write-Step 'seed skipped (no -Stubs). Run -Action seed to replay the sample events.'
    }
    Show-ComposeUrls
    Write-Step 'reset done'
}

function Invoke-KindReset {
    if (-not $Force) {
        Write-Warning 'reset permanently deletes the Kind cluster chronosml and everything in it. Re-run with -Force to confirm.'
        exit 1
    }
    if ($UseTerraform) {
        Write-Step 'reset: terraform destroy then apply (cluster and add-ons)'
        Invoke-Cmd @('terraform', ('-chdir=' + $TerraformDir), 'init')
        Invoke-Cmd @('terraform', ('-chdir=' + $TerraformDir), 'destroy', '-auto-approve')
        Invoke-Cmd @('terraform', ('-chdir=' + $TerraformDir), 'apply', '-auto-approve')
    }
    else {
        Write-Step 'reset: delete then create the Kind cluster (kind.ps1 does not install the add-ons: use -UseTerraform for ArgoCD, Rollouts and KEDA)'
        Invoke-Helper $KindScript @{ Action = 'delete'; DryRun = [bool]$DryRun }
        Invoke-Helper $KindScript @{ Action = 'create'; DryRun = [bool]$DryRun }
    }
    Write-Step 'bootstrap: ArgoCD project and root application (SealedSecrets under gitops/secrets must be committed and pushed first)'
    Invoke-Cmd @('kubectl', '--context', $KubeContext, 'apply', '-n', 'argocd', '-f', 'gitops/argocd/project.yaml', '-f', 'gitops/argocd/root.yaml')
    Write-Step 'wait: all ArgoCD Applications Healthy'
    Invoke-Cmd @('kubectl', '--context', $KubeContext, 'wait', '-n', 'argocd', '--for=jsonpath={.status.health.status}=Healthy', 'applications.argoproj.io', '--all', ('--timeout=' + $AppTimeoutSeconds + 's'))
    Show-KindUrls
    Write-Step 'reset done'
}

function Invoke-Scenario([string]$Name) {
    switch ($Name) {
        'scenario1' {
            Write-Step ('scenario 1: poisoned data is blocked, the trusted model stays active (mode ' + $ScenarioMode + ')')
            Invoke-Helper $Scenario1Script @{ Mode = $ScenarioMode; DryRun = [bool]$DryRun }
        }
        'scenario2' {
            Write-Step ('scenario 2: drift detection, retraining and gated promotion (mode ' + $ScenarioMode + ')')
            Invoke-Helper $Scenario2Script @{ Mode = $ScenarioMode; DryRun = [bool]$DryRun }
        }
        'scenario3' {
            Write-Step 'scenario 3: forecast lead time before the spike (offline replay in the forecaster image; the KEDA run is manual, see docs/runbooks/scenario-3-predictive-scaling.md)'
            Invoke-Cmd @('python', 'mlops/demo/scenario3_forecast.py')
        }
        'audit' {
            Write-Step 'audit: final security audit (report under reports/security-audit/)'
            Invoke-Helper $AuditScript @{ Quick = [bool]$Quick; DryRun = [bool]$DryRun }
        }
        'perf' {
            Write-Step 'perf: inference and end-to-end measurements on the real Compose stack (start it first, see docs/runbooks/load-tests.md)'
            Invoke-Cmd @('python', 'application/perf/measure_inference.py', '--profile', 'baseline', '--rate', '50', '--duration', '5m', '--container', 'inference-api')
            Invoke-Cmd @('python', 'application/perf/measure_e2e.py', '--profile', 'baseline', '--rate', '50', '--duration', '60s')
        }
    }
    Write-Step ($Name + ' done')
}

switch ($Target + ':' + $Action) {
    'compose:scenario1' { Invoke-Scenario $Action }
    'compose:scenario2' { Invoke-Scenario $Action }
    'compose:scenario3' { Invoke-Scenario $Action }
    'compose:audit' { Invoke-Scenario $Action }
    'compose:perf' { Invoke-Scenario $Action }
    'kind:scenario1' { Invoke-Scenario $Action }
    'kind:scenario2' { Invoke-Scenario $Action }
    'kind:scenario3' { Invoke-Scenario $Action }
    'kind:audit' { Invoke-Scenario $Action }
    'kind:perf' { Invoke-Scenario $Action }
    'compose:reset' { Invoke-ComposeReset }
    'compose:seed' { Invoke-ComposeSeed }
    'compose:status' {
        Write-Step 'status: docker compose ps'
        Invoke-Cmd ((Get-ComposeBase) + @('ps'))
    }
    'compose:urls' { Show-ComposeUrls }
    'kind:reset' { Invoke-KindReset }
    'kind:seed' {
        Write-Step 'seed: the producer runs as a cluster workload and publishes continuously. Check it:'
        Invoke-Cmd @('kubectl', '--context', $KubeContext, 'get', 'pods', '-n', 'chronosml-app')
    }
    'kind:status' {
        Write-Step 'status: ArgoCD applications, rollouts and scaled objects'
        Invoke-Cmd @('argocd', 'app', 'list')
        Invoke-Cmd @('kubectl', '--context', $KubeContext, 'get', 'rollout,scaledobject', '-A')
    }
    'kind:urls' { Show-KindUrls }
}
exit 0
