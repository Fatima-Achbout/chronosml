<#
.SYNOPSIS
  Seals the ChronosML Kubernetes secrets with Sealed Secrets (kubeseal) from a local env file.
.DESCRIPTION
  Windows PowerShell 5.1 compatible. Runs from the repository root whatever the current directory.
  For each entry of the secret inventory (docs/runbooks/secrets.md) it runs
    kubectl create secret generic <name> -n <namespace> --from-env-file=<temp file> --dry-run=client -o yaml
  piped to
    kubeseal --format yaml --controller-namespace kube-system
  and writes gitops/secrets/<namespace>/<name>.sealed.yaml.
  The env file (default .env) is never committed. .env.example (or any file holding the dev placeholder
  values) is refused unless -AllowDevPlaceholders is given.
  -DryRun lists the files it would write and the KEY NAMES only. It never prints values and does not
  need kubectl or kubeseal.
.EXAMPLE
  .\infrastructure\scripts\seal-secrets.ps1 -DryRun
  .\infrastructure\scripts\seal-secrets.ps1 -EnvFile .env
#>
[CmdletBinding()]
param(
    [string]$EnvFile = '.env',
    [switch]$DryRun,
    [switch]$AllowDevPlaceholders,
    [string]$ControllerNamespace = 'kube-system',
    [string]$KubeContext = ''
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$InvocationDir = (Get-Location).Path

# Secret inventory. SecretKey = key inside the Kubernetes Secret, EnvVar = variable read from the env file.
$postgresKeys = @(
    @{ SecretKey = 'POSTGRES_USER'; EnvVar = 'POSTGRES_USER' },
    @{ SecretKey = 'POSTGRES_PASSWORD'; EnvVar = 'POSTGRES_PASSWORD' }
)
$minioKeys = @(
    @{ SecretKey = 'AWS_ACCESS_KEY_ID'; EnvVar = 'AWS_ACCESS_KEY_ID' },
    @{ SecretKey = 'AWS_SECRET_ACCESS_KEY'; EnvVar = 'AWS_SECRET_ACCESS_KEY' }
)
$grafanaKeys = @(
    @{ SecretKey = 'admin-password'; EnvVar = 'GRAFANA_ADMIN_PASSWORD' }
)
$inventory = @()
foreach ($ns in @('chronosml-data', 'chronosml-app', 'chronosml-mlops')) {
    $inventory += , @{ Namespace = $ns; Name = 'chronosml-postgres'; Keys = $postgresKeys }
    $inventory += , @{ Namespace = $ns; Name = 'chronosml-minio'; Keys = $minioKeys }
}
$inventory += , @{ Namespace = 'chronosml-obs'; Name = 'chronosml-grafana'; Keys = $grafanaKeys }

$PlaceholderMarker = 'change-me'

# Resolve the env file relative to the caller's directory, then the repository root.
if ([System.IO.Path]::IsPathRooted($EnvFile)) {
    $envPath = $EnvFile
} elseif (Test-Path -LiteralPath (Join-Path $InvocationDir $EnvFile)) {
    $envPath = Join-Path $InvocationDir $EnvFile
} else {
    $envPath = Join-Path $RepoRoot $EnvFile
}
if (-not (Test-Path -LiteralPath $envPath -PathType Leaf)) {
    Write-Host ("Error: env file not found: " + $EnvFile + ". Copy .env.example to .env and set real values.")
    exit 1
}

# Parse KEY=VALUE lines (comments and blank lines ignored).
$envValues = @{}
foreach ($line in (Get-Content -LiteralPath $envPath -Encoding UTF8)) {
    $t = $line.Trim()
    if ($t -eq '' -or $t.StartsWith('#')) { continue }
    $idx = $t.IndexOf('=')
    if ($idx -lt 1) { continue }
    $k = $t.Substring(0, $idx).Trim()
    $v = $t.Substring($idx + 1).Trim()
    if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) {
        $v = $v.Substring(1, $v.Length - 2)
    }
    $envValues[$k] = $v
}

# Refuse the example file and dev placeholder values unless explicitly allowed.
$leaf = Split-Path -Leaf $envPath
$looksLikeExample = $leaf -like '*.example' -or $leaf -like '*example*'
$hasPlaceholder = $false
$missing = @()
foreach ($entry in $inventory) {
    foreach ($key in $entry.Keys) {
        if (-not $envValues.ContainsKey($key.EnvVar) -or $envValues[$key.EnvVar] -eq '') {
            if ($missing -notcontains $key.EnvVar) { $missing += $key.EnvVar }
        } elseif ($envValues[$key.EnvVar].Contains($PlaceholderMarker)) {
            $hasPlaceholder = $true
        }
    }
}
if (($looksLikeExample -or $hasPlaceholder) -and -not $AllowDevPlaceholders) {
    Write-Host "Error: the env file is an example file or contains dev placeholder values. Refusing to seal them."
    Write-Host "Use a real .env, or pass -AllowDevPlaceholders for a throwaway dev cluster."
    exit 1
}
if ($missing.Count -gt 0) {
    Write-Host ("Error: missing or empty variables in the env file: " + ($missing -join ', '))
    exit 1
}

function Get-OutputRelPath($entry) {
    return ('gitops/secrets/' + $entry.Namespace + '/' + $entry.Name + '.sealed.yaml')
}

if ($DryRun) {
    Write-Host "Dry run: nothing is written. Key names only, no values."
    foreach ($entry in $inventory) {
        $names = ($entry.Keys | ForEach-Object { $_.SecretKey }) -join ', '
        Write-Host ($entry.Namespace + '/' + $entry.Name + ' -> ' + (Get-OutputRelPath $entry) + ' [keys: ' + $names + ']')
    }
    exit 0
}

foreach ($tool in @('kubectl', 'kubeseal')) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Host ("Error: '" + $tool + "' not found on PATH. See docs/runbooks/secrets.md (Prerequisites).")
        exit 1
    }
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = $utf8NoBom
$ctxArgs = @()
if ($KubeContext -ne '') { $ctxArgs = @('--context', $KubeContext) }

foreach ($entry in $inventory) {
    $rel = Get-OutputRelPath $entry
    $target = Join-Path $RepoRoot ($rel -replace '/', '\')
    $tmp = [System.IO.Path]::GetTempFileName()
    try {
        $lines = $entry.Keys | ForEach-Object { $_.SecretKey + '=' + $envValues[$_.EnvVar] }
        [System.IO.File]::WriteAllText($tmp, (($lines -join "`n") + "`n"), $utf8NoBom)

        $plain = & kubectl @ctxArgs create secret generic $entry.Name --namespace $entry.Namespace `
            --from-env-file=$tmp --dry-run=client -o yaml
        if ($LASTEXITCODE -ne 0) { throw ("kubectl failed for " + $entry.Namespace + '/' + $entry.Name) }

        $sealed = $plain | & kubeseal @ctxArgs --format yaml --controller-namespace $ControllerNamespace
        if ($LASTEXITCODE -ne 0) { throw ("kubeseal failed for " + $entry.Namespace + '/' + $entry.Name) }

        $dir = Split-Path -Parent $target
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
        [System.IO.File]::WriteAllText($target, (($sealed -join "`n") + "`n"), $utf8NoBom)
        Write-Host ("wrote " + $rel)
    } catch {
        Write-Host ("Error: " + $_.Exception.Message)
        exit 1
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
    }
}
exit 0
