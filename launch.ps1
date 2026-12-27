$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.tools\relay-venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    $python = 'python'
}
& $python -m sutra.main
