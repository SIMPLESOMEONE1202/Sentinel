param(
    [string]$Python = 'py'
)
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    & $Python -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    & .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.lock
    if ($LASTEXITCODE -ne 0) { throw 'Locked dependency installation failed.' }
    & .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
    if ($LASTEXITCODE -ne 0) { throw 'Editable project installation failed.' }
}
finally {
    Pop-Location
}
