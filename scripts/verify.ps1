# =============================================================================
# Run every quality gate (Windows).
#
#     .\scripts\verify.ps1            all checks
#     .\scripts\verify.ps1 backend    backend only
#     .\scripts\verify.ps1 frontend   frontend only
# =============================================================================
param([string]$Target = 'all')

$ErrorActionPreference = 'Continue'
Set-Location (Join-Path $PSScriptRoot '..')

$failures = @()
$python = Join-Path (Get-Location) '.venv\Scripts\python.exe'

function Invoke-Step {
    param([string]$Name, [scriptblock]$Action)
    Write-Host "──► $Name" -ForegroundColor Blue
    & $Action
    if ($LASTEXITCODE -eq 0) {
        Write-Host "    ok" -ForegroundColor Green
    } else {
        Write-Host "    FAILED" -ForegroundColor Red
        $script:failures += $Name
    }
    Write-Host ''
}

if ($Target -in 'all', 'backend') {
    Write-Host '=== Backend ===' -ForegroundColor Cyan
    Push-Location apps\backend
    Invoke-Step 'ruff lint'   { & $python -m ruff check . }
    Invoke-Step 'ruff format' { & $python -m ruff format --check . }
    Invoke-Step 'mypy'        { & $python -m mypy app }
    Invoke-Step 'pytest'      { & $python -m pytest -q }
    Pop-Location
}

if ($Target -in 'all', 'frontend') {
    Write-Host '=== Frontend ===' -ForegroundColor Cyan
    Invoke-Step 'typecheck' { npm run typecheck --workspace '@cyberforge/frontend' }
    Invoke-Step 'vitest'    { npm run test      --workspace '@cyberforge/frontend' }
    Invoke-Step 'build'     { npm run build     --workspace '@cyberforge/frontend' }
}

if ($Target -eq 'all') {
    Write-Host '=== Infrastructure ===' -ForegroundColor Cyan
    Invoke-Step 'compose config'     { docker compose config --quiet }
    Invoke-Step 'monitoring profile' { docker compose --profile monitoring config --quiet }
}

Write-Host '─────────────────────────────────────────'
if ($failures.Count -eq 0) {
    Write-Host 'All checks passed.' -ForegroundColor Green
    exit 0
}
Write-Host "$($failures.Count) check(s) failed:" -ForegroundColor Red
$failures | ForEach-Object { Write-Host "  - $_" }
exit 1
