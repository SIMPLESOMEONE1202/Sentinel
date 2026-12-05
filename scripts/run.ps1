param(
    [string]$HostAddress = '127.0.0.1',
    [int]$Port = 8000,
    [string]$DatabasePath = ''
)
$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $repoRoot '.venv\Scripts\python.exe'
Push-Location $repoRoot
try {
    $env:PYTHONPATH = Join-Path $repoRoot 'src'
    if (-not [string]::IsNullOrWhiteSpace($DatabasePath)) {
        $env:SENTINEL_DB_PATH = $DatabasePath
    }
    if (Test-Path $pythonPath) {
        & $pythonPath -m uvicorn sentinel.main:app --host $HostAddress --port $Port
    }
    else {
        py -3.12 -m uvicorn sentinel.main:app --host $HostAddress --port $Port
    }
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
