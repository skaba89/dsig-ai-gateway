$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'setup_dev.py'
if (Get-Command py.exe -ErrorAction SilentlyContinue) {
    & py.exe -3 -B $scriptPath install @args
} else {
    & python.exe -B $scriptPath install @args
}
exit $LASTEXITCODE
