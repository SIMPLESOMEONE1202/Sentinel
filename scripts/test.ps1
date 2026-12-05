$repoRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $repoRoot '.venv\Scripts\python.exe'
Push-Location $repoRoot
try {
    if (Test-Path $pythonPath) {
        & $pythonPath -m pytest
    }
    else {
        py -3.12 -m pytest
    }
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
