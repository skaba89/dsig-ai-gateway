$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'setup_dev.py'
if (Get-Command py.exe -ErrorAction SilentlyContinue) {
    & py.exe -3 -B $scriptPath update @args
} else {
    & python.exe -B $scriptPath update @args
}
exit $LASTEXITCODE
