param(
    [Parameter(Mandatory = $true)][string]$Database,
    [Parameter(Mandatory = $true)][string]$RunId,
    [switch]$TamperCopy
)

$repoRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $repoRoot 'src'
$pythonPath = Join-Path $repoRoot '.venv\Scripts\python.exe'
if (Test-Path $pythonPath) {
    $python = $pythonPath
}
else {
    $python = 'py'
}

$arguments = @('-3.12', '-m', 'sentinel.audit_cli', '--database', $Database, '--run-id', $RunId)
if ($python -ne 'py') {
    $arguments = @('-m', 'sentinel.audit_cli', '--database', $Database, '--run-id', $RunId)
}
if ($TamperCopy) {
    $arguments += '--tamper-copy'
}
& $python @arguments
exit $LASTEXITCODE
