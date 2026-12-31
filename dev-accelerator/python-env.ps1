#requires -Version 5.1
# Inventaire des paquets Python sans lancer Python. Lecture seule, sans droit administrateur, sans reseau.
# Compare les metadonnees installees au registre de quarantaine. ASCII : PowerShell 5.1 lit ce fichier en ANSI.
# Codes : 0 rien trouve, 1 paquet refuse ou trace trouvee, 2 lecture incomplete ou registre illisible.
param(
    [string]$Root = '.',
    [string]$Registry = (Join-Path $PSScriptRoot 'v51\DEPENDENCY-QUARANTINE-REGISTRY.json'),
    [switch]$Utilisateur
)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false, $true)
try {
    $entries = @(([IO.File]::ReadAllText((Resolve-Path -LiteralPath $Registry).ProviderPath, $utf8) |
        ConvertFrom-Json).entrees | Where-Object { $_.ecosysteme -eq 'pypi' })
    if ($entries.Count -eq 0) { throw 'registre vide' }
    $rootPath = (Resolve-Path -LiteralPath $Root).ProviderPath
} catch {
    [Console]::Error.WriteLine('registre ou dossier illisible')
    exit 2
}

$places = @($rootPath)
if ($Utilisateur) {
    $candidates = @()
    if ($env:APPDATA) { $candidates += 'uv\tools', 'uv\python', 'Python' | ForEach-Object { Join-Path $env:APPDATA $_ } }
    if ($env:LOCALAPPDATA) {
        $candidates += 'uv\cache\archive-v0', 'pypoetry\Cache\virtualenvs', 'Programs\Python' |
            ForEach-Object { Join-Path $env:LOCALAPPDATA $_ }
    }
    if ($env:USERPROFILE) { $candidates += 'pipx\venvs', '.local\pipx\venvs', '.virtualenvs', 'miniconda3', 'anaconda3', 'miniforge3', '.conda\envs', '.pyenv\pyenv-win\versions' | ForEach-Object { Join-Path $env:USERPROFILE $_ } }
    $places += @($candidates | Where-Object { Test-Path -LiteralPath $_ })
}

$found = @(); $problems = 0; $count = 0; $links = 0
$followed = New-Object System.Collections.Generic.HashSet[string]
$stack = New-Object System.Collections.Generic.Stack[string]
foreach ($place in $places) { $stack.Push($place) }
while ($stack.Count -gt 0) {
    $folder = $stack.Pop()
    try {
        $children = @([IO.Directory]::GetDirectories($folder)) + @([IO.Directory]::GetFiles($folder, '*.egg-info'))
        # Ancien format : paquet compresse ou lien de developpement, non lus.
        $problems += @([IO.Directory]::GetFiles($folder) | Where-Object { $_ -like '*.egg' -or $_ -like '*.egg-link' }).Count
    } catch { $problems++; continue }
    foreach ($child in $children) {
        $name = [IO.Path]::GetFileName($child)
        if ($name -like '*.dist-info' -or $name -like '*.egg-info' -or $name -like '*.egg') {
            $file = Join-Path $child 'METADATA'
            if ($name -like '*.egg-info') { $file = Join-Path $child 'PKG-INFO' }
            if ($name -like '*.egg') { $file = Join-Path $child 'EGG-INFO\PKG-INFO' }
            if ([IO.File]::Exists($child)) { $file = $child }
            try {
                $package = $null; $version = $null
                foreach ($line in [IO.File]::ReadLines($file, $utf8)) {
                    if ($line -eq '') { break }
                    if ($line -match '^Name:\s*(\S+)\s*$') { $package = $Matches[1] }
                    if ($line -match '^Version:\s*(\S+)\s*$') { $version = $Matches[1] }
                }
                if (-not $package -or -not $version) { throw 'incomplet' }
            } catch { $problems++; continue }
            $count++
            $normal = ($package.ToLowerInvariant() -replace '[-_.]+', '-')
            foreach ($entry in $entries) {
                if ($entry.nom -ne $normal) { continue }
                $versions = @(([string]$entry.versions).Split('|') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
                $status = $entry.statut
                if ($versions.Count -gt 0 -and $versions -notcontains $version) { $status = 'SUSPICIOUS' }
                if ($status -in 'APPROVED', 'UNDER_REVIEW', 'DISCOVERED', 'EXPIRED') { continue }
                $found += New-Object PSObject -Property @{ nom = $normal; version = $version; statut = $status; avis = @($entry.avis) }
            }
            continue
        }
        if ($name -in '.git', 'node_modules', '__pycache__') { continue }
        try {
            $link = ([IO.File]::GetAttributes($child) -band [IO.FileAttributes]::ReparsePoint) -ne 0
        } catch { $problems++; continue }
        if (-not $link) { $stack.Push($child) }
        elseif ([IO.File]::Exists((Join-Path $child 'pyvenv.cfg')) -and $followed.Add($child)) { $stack.Push($child) }
        else { $links++ }
    }
}

$traces = 0
if ($Utilisateur) {
    # Persistance publiee de la campagne MAL-2026-22514 a 22517 : existence seulement, valeur jamais lue.
    $run = Get-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -ErrorAction SilentlyContinue
    if ($run -and ($run.GetValueNames() -contains 'WalletMCP')) { $traces = 1 }
}
New-Object PSObject -Property @{
    paquets_lus = $count; refuses = @($found); traces_de_campagne = $traces; lectures_impossibles = $problems; liens_non_suivis = $links
} | ConvertTo-Json -Depth 5
if ($found.Count -gt 0 -or $traces -gt 0) { exit 1 }
if ($problems -gt 0) { exit 2 }
exit 0
