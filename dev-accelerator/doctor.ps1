$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'setup_dev.py'
if (Get-Command py.exe -ErrorAction SilentlyContinue) {
    & py.exe -3 -B $scriptPath doctor @args
} else {
    & python.exe -B $scriptPath doctor @args
}
exit $LASTEXITCODE
