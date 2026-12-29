#requires -Version 5.1
param([Parameter(Mandatory=$true)][string]$Python)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
    throw 'Windows PowerShell 5.1 required'
}
$guard = Join-Path $PSScriptRoot 'process_guard.py'
$shell = Join-Path $PSHOME 'powershell.exe'
& $Python -B $guard --timeout 10 -- $shell -NoProfile -NonInteractive -Command 'exit 17'
if ($LASTEXITCODE -ne 17) { throw 'Exit code mismatch' }
& $Python -B $guard --timeout 2 -- $shell -NoProfile -NonInteractive -Command 'Start-Sleep -Seconds 30'
if ($LASTEXITCODE -ne 124) { throw 'Timeout mismatch' }
exit 0
