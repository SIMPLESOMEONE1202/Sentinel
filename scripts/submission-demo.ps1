param(
    [string]$PythonEnvironmentPath = '.venv',
    [int]$Port = 8765,
    [int]$SampleDays = 2,
    [switch]$ForceFrontendInstall
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$uiDirectory = Join-Path $repoRoot 'src\ui'
$pythonEnvironment = if ([System.IO.Path]::IsPathRooted($PythonEnvironmentPath)) {
    $PythonEnvironmentPath
} else {
    Join-Path $repoRoot $PythonEnvironmentPath
}
$pythonPath = Join-Path $pythonEnvironment 'Scripts\python.exe'
$sampleRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('sentinel-demo-' + [guid]::NewGuid().ToString('N'))
$server = $null
$totalWatch = [System.Diagnostics.Stopwatch]::StartNew()
$setupSeconds = 0.0
$pythonInstallSeconds = 0.0
$frontendInstallSeconds = 0.0
$frontendBuildSeconds = 0.0
$startupSeconds = 0.0
$simulationSeconds = 0.0
$successLines = $null

Push-Location $repoRoot
try {
    if (-not (Test-Path $pythonPath)) {
        $watch = [System.Diagnostics.Stopwatch]::StartNew()
        & py -3.12 -m venv $pythonEnvironment
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 virtual environment creation failed.' }
        $watch.Stop()
        $setupSeconds = $watch.Elapsed.TotalSeconds

        $watch.Restart()
        & $pythonPath -m pip install --disable-pip-version-check -r requirements.lock
        if ($LASTEXITCODE -ne 0) { throw 'Locked Python dependency installation failed.' }
        & $pythonPath -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
        if ($LASTEXITCODE -ne 0) { throw 'Editable project installation failed.' }
        $watch.Stop()
        $pythonInstallSeconds = $watch.Elapsed.TotalSeconds
    }
    $env:PYTHONPATH = Join-Path $repoRoot 'src'

    Push-Location $uiDirectory
    try {
        if ($ForceFrontendInstall -or -not (Test-Path (Join-Path $uiDirectory 'node_modules'))) {
            $watch = [System.Diagnostics.Stopwatch]::StartNew()
            & npm.cmd ci --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
            $watch.Stop()
            $frontendInstallSeconds = $watch.Elapsed.TotalSeconds
        }

        $watch = [System.Diagnostics.Stopwatch]::StartNew()
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend production build failed.' }
        $watch.Stop()
        $frontendBuildSeconds = $watch.Elapsed.TotalSeconds
    }
    finally {
        Pop-Location
    }

    [System.IO.Directory]::CreateDirectory($sampleRoot) | Out-Null
    $databasePath = Join-Path $sampleRoot 'sample.sqlite'
    $stdoutPath = Join-Path $sampleRoot 'server.stdout.log'
    $stderrPath = Join-Path $sampleRoot 'server.stderr.log'
    $env:SENTINEL_DB_PATH = $databasePath
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $server = Start-Process -FilePath $pythonPath `
        -ArgumentList @('-m', 'uvicorn', 'sentinel.main:app', '--host', '127.0.0.1', '--port', "$Port") `
        -WorkingDirectory $repoRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath

    $baseUrl = "http://127.0.0.1:$Port"
    $ready = $false
    for ($attempt = 0; $attempt -lt 100; $attempt++) {
        if ($server.HasExited) { throw "API process exited during startup. See $stderrPath" }
        try {
            $health = Invoke-RestMethod -Uri "$baseUrl/api/health" -TimeoutSec 2
            $homeResponse = Invoke-WebRequest -Uri $baseUrl -TimeoutSec 2 -UseBasicParsing
            if ($health.status -eq 'ok' -and $homeResponse.StatusCode -eq 200) {
                $ready = $true
                break
            }
        }
        catch {
            Start-Sleep -Milliseconds 200
        }
    }
    if (-not $ready) { throw "API and dashboard did not become ready. See $stderrPath" }
    $watch.Stop()
    $startupSeconds = $watch.Elapsed.TotalSeconds

    $requestBody = @{ scenario = 'baseline'; seed = 7123; total_days = $SampleDays } | ConvertTo-Json -Compress
    $run = Invoke-RestMethod -Uri "$baseUrl/api/runs" -Method Post -ContentType 'application/json' -Body $requestBody
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $progress = $null
    for ($attempt = 0; $attempt -lt 600; $attempt++) {
        $progress = Invoke-RestMethod -Uri "$baseUrl/api/runs/$($run.run_id)/progress" -TimeoutSec 5
        if ($progress.status -in @('completed', 'failed')) { break }
        Start-Sleep -Milliseconds 100
    }
    if ($null -eq $progress -or $progress.status -ne 'completed') {
        throw "Sample simulation did not complete: $($progress.status)"
    }
    $audit = Invoke-RestMethod -Uri "$baseUrl/api/runs/$($run.run_id)/audit/verify" -Method Post -TimeoutSec 30
    $watch.Stop()
    $simulationSeconds = $watch.Elapsed.TotalSeconds
    if (-not $audit.integrity.valid -or -not $audit.independent_audit.passed) {
        throw 'Sample run failed hash-chain or independent audit verification.'
    }
    $summary = Invoke-RestMethod -Uri "$baseUrl/api/runs/$($run.run_id)/summary"

    $successLines = @(
        'Sentinel V2 submission demonstration passed.',
        "Dashboard: $baseUrl/ (HTTP $($homeResponse.StatusCode)); API health: $($health.status)",
        "Run: $($run.run_id); scenario: baseline; seed: 7123; days: $($progress.completed_days)/$($progress.total_days); clients: $($summary.client_count)",
        "Audit: passed=$($audit.independent_audit.passed); chain_valid=$($audit.integrity.valid); findings=$($audit.independent_audit.findings.Count)"
    )
}
finally {
    if ($null -ne $server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
        $server.WaitForExit()
    }
    if (Test-Path $sampleRoot) {
        $resolvedSampleRoot = [System.IO.Path]::GetFullPath($sampleRoot)
        $resolvedTempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
        if (-not $resolvedSampleRoot.StartsWith($resolvedTempRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'Refusing to remove sample artifacts outside the temporary directory.'
        }
        Remove-Item -LiteralPath $resolvedSampleRoot -Recurse -Force
    }
    Remove-Item Env:SENTINEL_DB_PATH -ErrorAction SilentlyContinue
    Pop-Location
    $totalWatch.Stop()
}

if ($null -ne $successLines) {
    $successLines | Write-Output
    Write-Output ('Timings (seconds): venv_setup={0:N2}; python_dependencies={1:N2}; frontend_dependencies={2:N2}; frontend_build={3:N2}; app_startup={4:N2}; sample_run_and_audit={5:N2}; total={6:N2}' -f `
        $setupSeconds, $pythonInstallSeconds, $frontendInstallSeconds, $frontendBuildSeconds, $startupSeconds, $simulationSeconds, $totalWatch.Elapsed.TotalSeconds)
}
