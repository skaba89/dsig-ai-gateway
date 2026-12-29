$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'dsig.py'
if (Get-Command py.exe -ErrorAction SilentlyContinue) {
    & py.exe -3 -B $scriptPath @args
} else {
    & python.exe -B $scriptPath @args
}
exit $LASTEXITCODE
