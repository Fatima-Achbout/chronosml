<#
.SYNOPSIS
  ChronosML local Kind cluster helper (create, delete, status).
.DESCRIPTION
  Windows PowerShell 5.1 compatible. Runs from the repository root whatever the current directory.
  create = kind create cluster --config ..., then kubectl apply -f the namespaces manifest.
  -DryRun prints the exact kind/kubectl command lines and exits 0 without running them (kind is not required).
.EXAMPLE
  .\infrastructure\scripts\kind.ps1 -Action create -DryRun
  .\infrastructure\scripts\kind.ps1 -Action status
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('create', 'delete', 'status')]
    [string]$Action,

    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $RepoRoot

$ClusterName = 'chronosml'
$KubeContext = 'kind-chronosml'
$ConfigPath = 'infrastructure/kind/kind-config.yaml'
$NamespacesPath = 'infrastructure/k8s/namespaces/namespaces.yaml'

# Each command is an array: executable first, then its arguments.
$commands = @()
switch ($Action) {
    'create' {
        $commands += , @('kind', 'create', 'cluster', '--config', $ConfigPath)
        $commands += , @('kubectl', '--context', $KubeContext, 'apply', '-f', $NamespacesPath)
    }
    'delete' {
        $commands += , @('kind', 'delete', 'cluster', '--name', $ClusterName)
    }
    'status' {
        $commands += , @('kind', 'get', 'clusters')
        $commands += , @('kubectl', '--context', $KubeContext, 'get', 'nodes', '-o', 'wide')
        $commands += , @('kubectl', '--context', $KubeContext, 'get', 'namespaces', '-l', 'app.kubernetes.io/part-of=chronosml')
    }
}

if (-not $DryRun) {
    foreach ($tool in ($commands | ForEach-Object { $_[0] } | Select-Object -Unique)) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            Write-Host ("Error: '" + $tool + "' not found on PATH. See docs/runbooks/kind-cluster.md (Prerequisites).")
            exit 1
        }
    }
}

foreach ($c in $commands) {
    $line = $c -join ' '
    if ($DryRun) {
        Write-Host $line
        continue
    }
    Write-Host ('> ' + $line)
    $exe = $c[0]
    $rest = @()
    if ($c.Count -gt 1) { $rest = $c[1..($c.Count - 1)] }
    & $exe @rest
    if ($LASTEXITCODE -ne 0) {
        Write-Host ('Error: command failed with exit code ' + $LASTEXITCODE)
        exit $LASTEXITCODE
    }
}
exit 0
