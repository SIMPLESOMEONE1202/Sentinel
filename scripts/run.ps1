param(
    [string]$HostAddress = '127.0.0.1',
    [int]$Port = 8000,
    [string]$DatabasePath = '',
    [ValidateRange(1, 504)]
    [int]$BaselineDays = 504
)
$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $repoRoot '.venv\Scripts\python.exe'
$uiDirectory = Join-Path $repoRoot 'src\ui'
$previousAutoStart = $env:SENTINEL_AUTOSTART_BASELINE
$previousAutoStartDays = $env:SENTINEL_AUTOSTART_DAYS
$browserJob = $null
Push-Location $repoRoot
try {
    Push-Location $uiDirectory
    try {
        if (-not (Test-Path (Join-Path $uiDirectory 'node_modules'))) {
            & npm.cmd ci
            if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
        }
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend production build failed.' }
    }
    finally {
        Pop-Location
    }

    $env:PYTHONPATH = Join-Path $repoRoot 'src'
    $env:SENTINEL_AUTOSTART_BASELINE = '1'
    $env:SENTINEL_AUTOSTART_DAYS = "$BaselineDays"
    $dashboardUrl = "http://$HostAddress`:$Port"
    $browserJob = Start-Job -ArgumentList $dashboardUrl -ScriptBlock {
        param($Url)
        for ($attempt = 0; $attempt -lt 120; $attempt++) {
            try {
                $health = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 2
                if ($health.status -eq 'ok') {
                    Start-Process $Url
                    return
                }
            }
            catch {
                Start-Sleep -Milliseconds 250
            }
        }
    }
    Write-Host "Starting a new $BaselineDays-day baseline run. Dashboard: $dashboardUrl"
    if (-not [string]::IsNullOrWhiteSpace($DatabasePath)) {
        $env:SENTINEL_DB_PATH = $DatabasePath
    }
    if (Test-Path $pythonPath) {
        & $pythonPath -m uvicorn sentinel.main:app --host $HostAddress --port $Port --no-access-log
    }
    else {
        py -3.12 -m uvicorn sentinel.main:app --host $HostAddress --port $Port --no-access-log
    }
    exit $LASTEXITCODE
}
finally {
    if ($null -ne $browserJob) {
        if ($browserJob.State -eq 'Running') { Stop-Job -Job $browserJob -ErrorAction SilentlyContinue }
        Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
    }
    if ($null -eq $previousAutoStart) {
        Remove-Item Env:SENTINEL_AUTOSTART_BASELINE -ErrorAction SilentlyContinue
    }
    else {
        $env:SENTINEL_AUTOSTART_BASELINE = $previousAutoStart
    }
    if ($null -eq $previousAutoStartDays) {
        Remove-Item Env:SENTINEL_AUTOSTART_DAYS -ErrorAction SilentlyContinue
    }
    else {
        $env:SENTINEL_AUTOSTART_DAYS = $previousAutoStartDays
    }
    Pop-Location
}
