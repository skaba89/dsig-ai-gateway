<#
.SYNOPSIS
  R01/R19 - Inventaire disque du PC de developpement Windows (PowerShell 5.1), LECTURE SEULE.

.DESCRIPTION
  Mesure les volumes, Docker Desktop / WSL (disques virtuels), les caches des assistants
  (Claude Code, Codex, Cursor), npm, pip, uv, Playwright, Hugging Face et les arbres de
  travail git. Option -VpsHost : execute scripts/qualification/disk_audit.sh sur le VPS
  par SSH (lecture seule) et rapatrie le resultat.
  Ne supprime rien, ne compacte aucun disque virtuel, n'affiche aucun secret.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\qualification\disk_audit.ps1 -Out .\state\pc-audit
  powershell -File scripts\qualification\disk_audit.ps1 -VpsHost ubuntu@mon-vps -Out .\state\vps-audit
#>
[CmdletBinding()]
param(
  [string]$Out = (Join-Path (Get-Location) ("state\disk-audit-pc-" + (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ"))),
  [string[]]$Roots = @("$env:USERPROFILE\source", "$env:USERPROFILE\Documents\GitHub", "$env:USERPROFILE\dev"),
  [string]$VpsHost = ""
)
Set-StrictMode -Version 2
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force -Path $Out | Out-Null

function Get-DirMiB([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return $null }
  $sum = (Get-ChildItem -LiteralPath $Path -Recurse -Force -File -ErrorAction SilentlyContinue |
          Measure-Object -Property Length -Sum).Sum
  if ($null -eq $sum) { $sum = 0 }
  return [math]::Round($sum / 1MB, 1)
}

# 1. Volumes
Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" |
  Select-Object DeviceID, @{n="TailleGio";e={[math]::Round($_.Size/1GB,1)}},
                @{n="LibreGio";e={[math]::Round($_.FreeSpace/1GB,1)}},
                @{n="UtilisePct";e={if ($_.Size) {[math]::Round(100*(1-$_.FreeSpace/$_.Size),1)} else {0}}} |
  Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $Out "01-volumes.csv")

# 2. Disques virtuels WSL / Docker Desktop (taille seulement ; aucune compaction)
$vhdx = @()
foreach ($base in @("$env:LOCALAPPDATA\Docker", "$env:LOCALAPPDATA\Packages", "$env:LOCALAPPDATA\wsl")) {
  if (Test-Path -LiteralPath $base) {
    $vhdx += Get-ChildItem -LiteralPath $base -Recurse -Force -Filter *.vhdx -ErrorAction SilentlyContinue
  }
}
$vhdx | Select-Object FullName, @{n="Gio";e={[math]::Round($_.Length/1GB,2)}}, LastWriteTime |
  Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $Out "02-vhdx.csv")

# 3. Docker (si present) : synthese seulement
if (Get-Command docker -ErrorAction SilentlyContinue) {
  docker system df 2>&1 | Out-File -Encoding UTF8 (Join-Path $Out "03-docker-df.txt")
}

# 4. Caches des assistants et des outils
$caches = [ordered]@{
  "Claude Code (versions)" = "$env:USERPROFILE\.local\share\claude"
  "Claude Code (projets)"  = "$env:USERPROFILE\.claude\projects"
  "Codex"                  = "$env:USERPROFILE\.codex"
  "Cursor (config)"        = "$env:APPDATA\Cursor"
  "Cursor (programme)"     = "$env:LOCALAPPDATA\Programs\cursor"
  "npm"                    = "$env:LOCALAPPDATA\npm-cache"
  "pip"                    = "$env:LOCALAPPDATA\pip\Cache"
  "uv"                     = "$env:LOCALAPPDATA\uv\cache"
  "Playwright"             = "$env:LOCALAPPDATA\ms-playwright"
  "Hugging Face"           = "$env:USERPROFILE\.cache\huggingface"
  "Ollama (modeles)"       = "$env:USERPROFILE\.ollama\models"
  "Temp"                   = "$env:TEMP"
}
$rows = foreach ($k in $caches.Keys) {
  New-Object PSObject -Property @{ Element = $k; Chemin = $caches[$k]; MiB = (Get-DirMiB $caches[$k]) }
}
$rows | Sort-Object MiB -Descending | Select-Object Element, MiB, Chemin |
  Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $Out "04-caches.csv")

# 5. Versions installees des assistants
$ver = foreach ($c in @("claude", "codex", "cursor", "git", "docker", "node", "python")) {
  $cmd = Get-Command $c -ErrorAction SilentlyContinue
  $v = ""
  if ($cmd) { $v = (& $c --version 2>&1 | Select-Object -First 1) -as [string] }
  New-Object PSObject -Property @{ Outil = $c; Version = $v; Chemin = $(if ($cmd) { $cmd.Source } else { "" }) }
}
$ver | Select-Object Outil, Version, Chemin | Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $Out "05-versions.csv")

# 6. Arbres de travail git et node_modules
$wt = foreach ($r in $Roots) {
  if (Test-Path -LiteralPath $r) {
    Get-ChildItem -LiteralPath $r -Directory -Force -ErrorAction SilentlyContinue | Where-Object {
      Test-Path -LiteralPath (Join-Path $_.FullName ".git")
    } | ForEach-Object {
      $nm = Join-Path $_.FullName "node_modules"
      New-Object PSObject -Property @{
        Depot = $_.FullName; MiB = (Get-DirMiB $_.FullName)
        NodeModulesMiB = (Get-DirMiB $nm); Modifie = $_.LastWriteTime.ToString("yyyy-MM-dd")
      }
    }
  }
}
$wt | Sort-Object MiB -Descending | Select-Object Depot, MiB, NodeModulesMiB, Modifie |
  Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $Out "06-worktrees.csv")

# 7. VPS (facultatif) : inventaire en lecture seule par SSH
if ($VpsHost) {
  $remote = "/tmp/dsig-disk-audit-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
  ssh $VpsHost "mkdir -p $remote/bin" | Out-Null
  scp -q (Join-Path $PSScriptRoot "qlib.sh") (Join-Path $PSScriptRoot "disk_audit.sh") "${VpsHost}:$remote/bin/"
  ssh $VpsHost "bash $remote/bin/disk_audit.sh --out $remote/out" |
    Out-File -Encoding UTF8 (Join-Path $Out "10-vps.txt")
  scp -r -q "${VpsHost}:$remote/out" (Join-Path $Out "vps") 2>&1 | Out-Null
  "Inventaire VPS copie ; le repertoire distant $remote reste a supprimer a la main apres lecture." |
    Out-File -Append -Encoding UTF8 (Join-Path $Out "10-vps.txt")
}

Write-Host "Inventaire ecrit dans $Out (a garder hors du depot public)."
