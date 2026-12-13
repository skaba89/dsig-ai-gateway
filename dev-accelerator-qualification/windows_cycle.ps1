# Cycle reel de l'installeur candidat sous Windows PowerShell 5.1. ASCII uniquement.
# Usage : powershell -File windows_cycle.ps1 -Repo <depot candidat>
param([Parameter(Mandatory = $true)][string]$Repo, [ValidateSet('origine', 'corrige')][string]$Candidat = 'origine')
$ErrorActionPreference = 'Stop'
$failures = New-Object System.Collections.ArrayList
$module = Join-Path $Repo 'dev-accelerator'

function Check([string]$name, [bool]$ok) {
    if ($ok) { Write-Host "PASS $name" } else { Write-Host "FAIL $name"; [void]$failures.Add($name) }
}
function Run([string]$script, [string[]]$options) {
    # Nouveau processus 5.1 : on observe le vrai code de sortie, comme un utilisateur.
    $psi = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $module $script)) + $options
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $script:output = (& powershell.exe $psi 2>&1 | Out-String)
    $script:code = $LASTEXITCODE
    $ErrorActionPreference = $previous
}
function Managed {
    $roots = '.agents', '.claude', '.cursor', 'AGENTS.md', 'CLAUDE.md' | ForEach-Object { Join-Path $Repo $_ }
    @($roots | Where-Object { Test-Path -LiteralPath $_ } |
        ForEach-Object { Get-ChildItem -LiteralPath $_ -Recurse -File -Force }).Count
}

Check "Windows PowerShell 5.1 ($($PSVersionTable.PSVersion))" ($PSVersionTable.PSVersion.Major -eq 5)
Run 'doctor.ps1' @();                 Check 'doctor : code 0, aucune ecriture' (($code -eq 0) -and ((Managed) -eq 0))
Run 'install.ps1' @('--dry-run');     Check 'dry-run : code 0, aucune ecriture' (($code -eq 0) -and ((Managed) -eq 0))
Run 'install.ps1' @('--audit');       Check 'audit : code 0, aucune ecriture' (($code -eq 0) -and ((Managed) -eq 0))
Run 'install.ps1' @();                $installed = Managed
Check "installation : $installed fichiers" (($code -eq 0) -and ($installed -eq 43))
Run 'install.ps1' @();                Check 'idempotence : 0 changement' (($code -eq 0) -and ($output -match 'appliqu\S+ 0'))

$skill = Join-Path $Repo '.claude\skills\dsig-ci\SKILL.md'
$bytes = [IO.File]::ReadAllBytes($skill)
$text = [Text.Encoding]::UTF8.GetString($bytes)
Check 'contenu UTF-8 sans BOM, fins de ligne LF' (($bytes[0] -eq 0x2D) -and (-not $text.Contains("`r")))

[IO.File]::WriteAllText($skill, 'modification locale')
Run 'update.ps1' @();                 Check 'update refuse une modification locale' ($code -ne 0)
Run 'uninstall.ps1' @();              Check 'uninstall refuse une modification locale' ($code -ne 0)
Check 'modification locale conservee' ([IO.File]::ReadAllText($skill) -eq 'modification locale')
[IO.File]::WriteAllBytes($skill, $bytes)

Run 'uninstall.ps1' @();              Check 'desinstallation complete' (($code -eq 0) -and ((Managed) -eq 0))
Run 'update.ps1' @('--rollback');     Check 'rollback : fichiers restaures' (($code -eq 0) -and ((Managed) -eq 43))
Run 'uninstall.ps1' @();              Check 'desinstallation finale' (($code -eq 0) -and ((Managed) -eq 0))

$claude = Join-Path $Repo 'CLAUDE.md'
[IO.File]::WriteAllText($claude, 'regles existantes')
Run 'install.ps1' @()
$kept = [IO.File]::ReadAllText($claude) -eq 'regles existantes'
if ($Candidat -eq 'origine') {
    Check 'CLAUDE.md existant preserve, installation refusee' (($code -ne 0) -and $kept -and ((Managed) -eq 1))
} else {
    Check 'CLAUDE.md existant preserve, reste installe' (($code -eq 0) -and $kept -and ((Managed) -eq 43))
    Run 'uninstall.ps1' @()
    Check 'CLAUDE.md preserve apres desinstallation' (($code -eq 0) -and (Test-Path $claude) -and ((Managed) -eq 1))
    $other = Join-Path $env:TEMP ('cible ' + [guid]::NewGuid())
    git init -q $other
    Run 'install.ps1' @('--target', $other)
    $n = @(Get-ChildItem -LiteralPath $other -Recurse -File -Filter 'SKILL.md').Count
    Check 'autre depot : 40 copies de skills, aucune consigne' (($code -eq 0) -and ($n -eq 40) -and
        -not (Test-Path (Join-Path $other 'AGENTS.md')))
}
Remove-Item -LiteralPath $claude

if ($failures.Count) { Write-Host "$($failures.Count) echec(s)"; exit 1 }
Write-Host 'cycle complet reussi'
