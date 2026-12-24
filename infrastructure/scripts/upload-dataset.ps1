<#
.SYNOPSIS
  Uploads the producer dataset to the MinIO of the local Kind cluster (object data/producer/creditcard.csv).
.DESCRIPTION
  Windows PowerShell 5.1 compatible. Runs from the repository root whatever the current directory.
  Opens a kubectl port-forward to Service minio, then copies the file with the pinned mc image. The MinIO
  credentials are read from the Secret chronosml-minio and passed through the environment, never printed.
  -DryRun prints what it would do and runs nothing.
.EXAMPLE
  .\infrastructure\scripts\upload-dataset.ps1 -DryRun
  .\infrastructure\scripts\upload-dataset.ps1 -KubeContext kind-chronosml
#>
[CmdletBinding()]
param(
    [string]$Dataset = 'data/creditcard.csv',
    [string]$Object = 'data/producer/creditcard.csv',
    [string]$KubeContext = 'kind-chronosml',
    [int]$LocalPort = 19000,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $RepoRoot

# Same image as minio.mcImage of the chronosml-data chart.
$McImage = 'pgsty/mc:RELEASE.2026-11-12T00-00-00Z'
$Namespace = 'chronosml-data'
$path = if ([System.IO.Path]::IsPathRooted($Dataset)) { $Dataset } else { Join-Path $RepoRoot $Dataset }

if ($DryRun) {
    Write-Host ('kubectl --context ' + $KubeContext + ' -n ' + $Namespace + ' port-forward svc/minio ' + $LocalPort + ':9000')
    Write-Host ('docker run --rm ' + $McImage + ' mc cp ' + $Dataset + ' minio/' + $Object)
    exit 0
}
if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
    Write-Host ('Error: dataset not found: ' + $Dataset + '. Generate it with: python data/generate_dataset.py')
    exit 1
}
foreach ($tool in @('kubectl', 'docker')) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Write-Host ("Error: '" + $tool + "' not found on PATH."); exit 1 }
}

function Get-SecretValue([string]$Key) {
    $b64 = & kubectl --context $KubeContext -n $Namespace get secret chronosml-minio -o ("jsonpath={.data." + $Key + "}")
    if ($LASTEXITCODE -ne 0 -or -not $b64) { Write-Host ('Error: cannot read key ' + $Key + ' of Secret chronosml-minio'); exit 1 }
    return [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($b64))
}

$env:MC_USER = Get-SecretValue 'AWS_ACCESS_KEY_ID'
$env:MC_PASS = Get-SecretValue 'AWS_SECRET_ACCESS_KEY'
$forwardArgs = @('--context', $KubeContext, '-n', $Namespace, 'port-forward', 'svc/minio', ([string]$LocalPort + ':9000'))
$forward = Start-Process -FilePath 'kubectl' -ArgumentList $forwardArgs -PassThru -WindowStyle Hidden
$code = 1
try {
    $script = 'i=0; until mc alias set m http://host.docker.internal:' + $LocalPort + ' $MC_USER $MC_PASS >/dev/null 2>&1 && mc ls m/' + $Object.Split('/')[0] + ' >/dev/null 2>&1; do ' +
        'i=$((i+1)); [ $i -ge 90 ] && echo MinIO or its bucket is not ready && exit 1; sleep 1; done; ' +
        'mc cp --quiet /in/dataset.csv m/' + $Object + ' && mc stat m/' + $Object
    & docker run --rm -e MC_USER -e MC_PASS -e MC_CONFIG_DIR=/tmp/.mc -v ($path + ':/in/dataset.csv:ro') --entrypoint /bin/sh $McImage -c $script
    $code = $LASTEXITCODE
} finally {
    Stop-Process -Id $forward.Id -Force -ErrorAction SilentlyContinue
    Remove-Item Env:MC_USER, Env:MC_PASS -ErrorAction SilentlyContinue
}
if ($code -ne 0) { Write-Host 'Error: upload failed'; exit $code }
Write-Host ('uploaded ' + $Dataset + ' to ' + $Object)
exit 0
