# Operate the signed ISHCHI release from PowerShell.
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('Start', 'Stop', 'Status')]
    [string]$Action,
    [string]$ProductionRoot = 'D:/ISHCHI/production',
    [string]$Python,
    [string]$OpenSSL = 'C:/Program Files/Git/usr/bin/openssl.exe',
    [string]$Cosign
)

$ErrorActionPreference = 'Stop'
if (-not $Python) {
    $Python = Join-Path $PSScriptRoot '../backend/.venv/Scripts/python.exe'
}
if (-not $Cosign) {
    $installedCosign = Join-Path $ProductionRoot 'release/cosign-v3.1.6.exe'
    $Cosign = if (Test-Path -LiteralPath $installedCosign -PathType Leaf) { $installedCosign } else { 'cosign' }
}
$context = 'desktop-linux'
$project = 'ishchi-production'
$services = @('postgres-production', 'redis-production', 'backend', 'gateway')
$compose = @(
    '--context', $context, 'compose', '--project-name', $project,
    '--env-file', (Join-Path $ProductionRoot 'secrets/release.env'),
    '-f', (Join-Path $PSScriptRoot 'compose.production.yml'),
    '-f', (Join-Path $PSScriptRoot 'compose.on-demand.yml')
)

if ($Action -eq 'Status') {
    & docker @compose ps --all @services
    if ($LASTEXITCODE -ne 0) { throw 'Could not read ISHCHI service status.' }
    return
}

$lockPath = Join-Path $ProductionRoot 'state/operation.lock'
try {
    $lock = [IO.File]::Open($lockPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
} catch [IO.IOException] {
    throw "ISHCHI could not acquire the operation lock at $lockPath."
}
try {
    $payload = @{operation = $Action.ToLowerInvariant(); pid = $PID; started_utc = [DateTime]::UtcNow.ToString('o')}
    $bytes = [Text.Encoding]::UTF8.GetBytes(($payload | ConvertTo-Json -Compress))
    $lock.Write($bytes, 0, $bytes.Length)
    $lock.Flush()

    if ($Action -eq 'Stop') {
        & docker @compose stop gateway backend
        if ($LASTEXITCODE -ne 0) { throw 'Could not stop the ISHCHI application.' }
        & docker @compose stop redis-production postgres-production
        if ($LASTEXITCODE -ne 0) { throw 'Could not stop ISHCHI PostgreSQL and Redis.' }
        return
    }

    Push-Location (Split-Path -Parent $PSScriptRoot)
    try {
        @'
import os
import sys
from pathlib import Path

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.production"
sys.path.insert(0, "backend")
from apps.common import production_authorization as auth

root = Path(sys.argv[1])
auth.TRUST = root / "trust"
auth.TICKET = root / "secrets/runtime-approval"
auth.INTERLOCK = root / "secrets/interlock"
auth.OPENSSL = sys.argv[2]
auth.authorize("database", {**auth.DB, "user": auth.ROLES["runtime"]}, "connect", "runtime")
auth.authorize("redis", auth.REDIS, "cache", "runtime")
auth.authorize("redis", auth.REDIS, "lock", "runtime")
'@ | & $Python -B - $ProductionRoot $OpenSSL
        if ($LASTEXITCODE -ne 0) { throw 'An active owner-signed runtime grant is required.' }
        & $Python -B (Join-Path $PSScriptRoot 'production_preflight.py') --release --openssl $OpenSSL --cosign $Cosign
        if ($LASTEXITCODE -ne 0) { throw 'The signed release failed preflight.' }
    } finally {
        Pop-Location
    }

    foreach ($volume in 'pgdata', 'redisdata', 'media', 'static') {
        & docker --context $context volume inspect --format '{{.Name}}' "${project}_$volume" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Existing ISHCHI volume ${project}_$volume is missing." }
    }
    & docker @compose up --detach --wait --wait-timeout 90 --no-build --pull never postgres-production redis-production
    if ($LASTEXITCODE -ne 0) { throw 'ISHCHI PostgreSQL or Redis failed to start.' }
    & docker @compose up --detach --wait --wait-timeout 90 --no-build --pull never backend gateway
    if ($LASTEXITCODE -ne 0) { throw 'ISHCHI backend or gateway failed to start.' }
} finally {
    $lock.Dispose()
    Remove-Item -LiteralPath $lockPath
}
