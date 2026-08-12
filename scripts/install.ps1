<#
.SYNOPSIS
    CyberForge single-host installer for Windows.

.DESCRIPTION
    Idempotent: safe to re-run. Secrets are generated on the first run only,
    so re-running never invalidates live sessions or makes stored encrypted
    secrets (TOTP, OIDC client secrets) unreadable.

.EXAMPLE
    .\scripts\install.ps1
#>

[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

function Write-Step { param([string]$Message) Write-Host "==> $Message" -ForegroundColor White }
function Write-Ok   { param([string]$Message) Write-Host "  [ok] $Message" -ForegroundColor Green }
function Write-Warn { param([string]$Message) Write-Host "  [!]  $Message" -ForegroundColor Yellow }
function Stop-WithError {
    param([string]$Message)
    Write-Host "  [x] $Message" -ForegroundColor Red
    exit 1
}

# ------------------------------------------------------------------ preflight

Write-Step 'Checking prerequisites'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-WithError 'docker is not installed - see https://docs.docker.com/desktop/install/windows-install/'
}

docker compose version *> $null
if (-not $?) { Stop-WithError 'docker compose is not available (needs Docker Compose v2)' }
Write-Ok 'docker and compose present'

docker info *> $null
if (-not $?) { Stop-WithError 'cannot talk to the Docker daemon - is Docker Desktop running?' }
Write-Ok 'docker daemon reachable'

# ------------------------------------------------------------------- secrets

Write-Step 'Configuring'

function New-Secret {
    param([int]$Bytes = 32)
    $buffer = New-Object byte[] $Bytes
    # `RandomNumberGenerator::Fill` is .NET Core only, so it throws under
    # Windows PowerShell 5.1. `Create().GetBytes()` exists on both runtimes.
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer) } finally { $rng.Dispose() }
    # Hex rather than base64: the value goes into a .env file, and base64 can
    # contain characters that dotenv parsers treat specially.
    ($buffer | ForEach-Object { $_.ToString('x2') }) -join ''
}

function Get-DockerSocketGid {
    <#
    .SYNOPSIS
        The group that owns the Docker socket, as the daemon actually presents it.
    .DESCRIPTION
        This cannot be assumed. A Linux host uses the `docker` group, commonly
        999; Docker Desktop runs the daemon inside its own VM and presents the
        socket as root:root, gid 0. Hardcoding 999 left the container unable to
        read the socket on Docker Desktop, so `stat` it through a throwaway
        container - the one place that sees the socket the way the backend will.
    #>
    $gid = docker run --rm -v /var/run/docker.sock:/var/run/docker.sock alpine:3.21 `
        stat -c '%g' /var/run/docker.sock 2>$null
    if ($? -and $gid -match '^\d+$') { return $gid.Trim() }
    Write-Warn 'could not determine the Docker socket group; falling back to 999'
    return '999'
}

if (Test-Path .env) {
    Write-Ok '.env already exists - leaving secrets untouched'
    Write-Warn 'regenerating CYBERFORGE_SECRET_KEY would invalidate sessions and make stored TOTP/OIDC secrets unreadable'

    # DOCKER_GID is not a secret, and a stale one silently costs the platform
    # its Docker connection - so it is reconciled even on an existing file.
    $dockerGid = Get-DockerSocketGid
    $existing = Get-Content .env -Raw
    if ($existing -notmatch "(?m)^DOCKER_GID=$dockerGid\s*$") {
        if ($existing -match '(?m)^DOCKER_GID=') {
            $existing = $existing -replace '(?m)^DOCKER_GID=.*', "DOCKER_GID=$dockerGid"
        } else {
            $existing += "`nDOCKER_GID=$dockerGid"
        }
        [System.IO.File]::WriteAllText(
            (Join-Path $RepoRoot '.env'), $existing, (New-Object System.Text.UTF8Encoding $false)
        )
        Write-Ok "DOCKER_GID updated to $dockerGid"
    }
} else {
    if (-not (Test-Path .env.example)) { Stop-WithError '.env.example is missing; is this a complete checkout?' }

    $secretKey = New-Secret 32
    $postgresPassword = New-Secret 12
    $minioPassword = New-Secret 12
    $adminPassword = New-Secret 8

    # Substitute against .env.example in memory and write .env only once every
    # value is in place. Copying first and editing after meant a failure
    # part-way left a .env full of the example placeholders — which the
    # `Test-Path .env` branch above would then honour on the next run, starting
    # the stack with `dev-only-insecure-secret-key-change-me`.
    $content = Get-Content .env.example -Raw
    $replacements = @{
        'CYBERFORGE_SECRET_KEY'              = $secretKey
        'POSTGRES_PASSWORD'                  = $postgresPassword
        'MINIO_ROOT_PASSWORD'                = $minioPassword
        'CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD' = $adminPassword
        'DOCKER_GID'                         = (Get-DockerSocketGid)
    }

    foreach ($key in $replacements.Keys) {
        $value = $replacements[$key]
        if ($content -match "(?m)^$key=") {
            $content = $content -replace "(?m)^$key=.*", "$key=$value"
        } else {
            $content += "`n$key=$value"
        }
    }
    # Not `Set-Content -Encoding utf8`: under PowerShell 5.1 that emits a BOM,
    # and compose's dotenv parser reads it as part of the first key's name.
    [System.IO.File]::WriteAllText(
        (Join-Path $RepoRoot '.env'), $content, (New-Object System.Text.UTF8Encoding $false)
    )

    Write-Ok 'generated .env with fresh secrets'

    Write-Host ''
    Write-Host '  First administrator' -ForegroundColor White
    Write-Host "    username: admin"
    Write-Host "    password: $adminPassword"
    Write-Host ''
    Write-Host '  Stored in .env as CYBERFORGE_BOOTSTRAP_ADMIN_PASSWORD. Change it after' -ForegroundColor DarkGray
    Write-Host '  signing in, then enable two-factor authentication under Security.' -ForegroundColor DarkGray
    Write-Host ''
}

# --------------------------------------------------------------------- build

Write-Step 'Building images (first run takes a few minutes)'
docker compose build --pull
if (-not $?) { Stop-WithError 'image build failed' }
Write-Ok 'images built'

Write-Step 'Starting the stack'
docker compose up -d
if (-not $?) { Stop-WithError 'failed to start containers' }
Write-Ok 'containers started'

# -------------------------------------------------------------------- verify

Write-Step 'Waiting for the API to become ready'

function Get-EnvValue {
    param([string]$Key, [string]$Default)
    $line = Select-String -Path .env -Pattern "^$Key=" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($line) { ($line.Line -split '=', 2)[1] } else { $Default }
}

$backendPort = Get-EnvValue 'BACKEND_HOST_PORT' '8000'
$frontendPort = Get-EnvValue 'FRONTEND_HOST_PORT' '3000'

$ready = $false
foreach ($attempt in 1..60) {
    try {
        $response = Invoke-RestMethod -Uri "http://localhost:$backendPort/health/ready" -TimeoutSec 3
        $ready = $true
        break
    } catch {
        Start-Sleep -Seconds 2
    }
}

if (-not $ready) {
    Write-Warn 'the API did not become ready within 120s'
    Write-Warn 'check the logs:  docker compose logs backend'
    exit 1
}

Write-Ok 'API is ready'
Write-Host "  status: $($response.status)"
foreach ($component in $response.components) {
    Write-Host "    $($component.name): $($component.status)"
}

Write-Host ''
Write-Host 'CyberForge is running.' -ForegroundColor Green
Write-Host ''
Write-Host "  Application   http://localhost:$frontendPort"
Write-Host "  API docs      http://localhost:$backendPort/docs"
Write-Host "  Health        http://localhost:$backendPort/health/ready"
Write-Host ''
Write-Host '  Logs          docker compose logs -f backend'
Write-Host '  Stop          docker compose down'
Write-Host '  Reset         docker compose down -v      (deletes all data)'
Write-Host ''
Write-Host '  Monitoring    docker compose --profile monitoring up -d'
Write-Host '  Split worker  docker compose --profile worker up -d'
Write-Host ''
