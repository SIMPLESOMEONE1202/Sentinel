$repoRoot = Split-Path -Parent $PSScriptRoot
$uiDirectory = Join-Path $repoRoot 'src\ui'
Push-Location $uiDirectory
try {
    if (-not (Test-Path (Join-Path $uiDirectory 'node_modules'))) {
        throw "Frontend dependencies are missing. Run 'npm.cmd install' in src\ui first."
    }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend TypeScript check or production build failed.' }
}
finally {
    Pop-Location
}
