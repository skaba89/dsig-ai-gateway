# PowerShell 5.1. Test the committed HEAD, never the caller's working files.
param(
    [Parameter(Mandatory = $true)][string]$Repo,
    [ValidateSet('origine', 'corrige')][string]$Candidat = 'corrige',
    [switch]$PrepareCursor
)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
    throw 'Windows PowerShell 5.1 required'
}
foreach ($key in 'GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE','GIT_COMMON_DIR') {
    if (Test-Path "Env:$key") { throw "Unset $key before testing" }
}
$source = (Resolve-Path -LiteralPath $Repo).ProviderPath
$revision = git -C $source rev-parse --verify 'HEAD^{commit}'
if ($LASTEXITCODE -ne 0 -or $revision -notmatch '^[a-f0-9]{40,64}$') { throw 'Invalid Git revision' }
$trees = New-Object System.Collections.ArrayList
$checks = New-Object System.Collections.ArrayList
$probe = $null
$prefix = 'DSIG ' + [char]0xE9 + ' '

function New-DsigTestTree {
    $target = Join-Path ([IO.Path]::GetTempPath()) ($prefix + [guid]::NewGuid())
    if (Test-Path -LiteralPath $target) { throw 'Temporary directory exists' }
    git -C $source worktree add --quiet --detach $target $revision
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create worktree' }
    [void]$trees.Add($target)
    foreach ($name in '.agents','.claude','.cursor','AGENTS.md','CLAUDE.md') {
        if (Test-Path -LiteralPath (Join-Path $target $name)) { throw "Reserved path already tracked: $name" }
    }
    return $target
}

function Assert-DsigCheck([string]$Name, [bool]$Ok) {
    if (-not $Ok) { throw "FAIL $Name" }
    [void]$checks.Add($Name)
    Write-Host "PASS $Name"
}

function Invoke-DsigScript([string]$ScriptName, [string[]]$Options) {
    $arguments = @('-NoProfile', '-NonInteractive', '-File', (Join-Path $module $ScriptName)) + $Options
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $script:output = (& "$PSHOME\powershell.exe" @arguments 2>&1 | Out-String)
        $script:code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
}

function Get-DsigFileCount {
    $roots = '.agents','.claude','.cursor','AGENTS.md','CLAUDE.md' | ForEach-Object { Join-Path $work $_ }
    return @($roots | Where-Object { Test-Path -LiteralPath $_ } |
        ForEach-Object { Get-ChildItem -LiteralPath $_ -Recurse -File -Force }).Count
}

function Test-DsigCursorFiles {
    $catalog = [IO.File]::ReadAllText((Join-Path $module 'catalog.json')) | ConvertFrom-Json
    $names = @($catalog.PSObject.Properties.Name)
    Assert-DsigCheck '20 catalog entries' ($names.Count -eq 20)
    $rule = '.cursor\rules\dsig.mdc'
    $expected = [IO.File]::ReadAllText((Join-Path $module "adapters\$rule"))
    Assert-DsigCheck 'Cursor rule' ([IO.File]::ReadAllText((Join-Path $work $rule)) -ceq $expected)
    $files = @($rule)
    foreach ($name in $names) {
        if ($name -cnotmatch '^dsig-[a-z0-9-]+$') { throw 'Invalid skill name' }
        $file = ".agents\skills\$name\SKILL.md"
        if ([IO.File]::ReadAllText((Join-Path $work $file)) -cne $catalog.$name) { throw "Mismatch $name" }
        $files += $file
    }
    Assert-DsigCheck '20 shared skill files' ($files.Count -eq 21)
    if ($PrepareCursor) {
        $folder = Join-Path ([IO.Path]::GetTempPath()) ('DSIG-Cursor-' + [guid]::NewGuid())
        New-Item -ItemType Directory -Path $folder | Out-Null
        foreach ($file in $files) {
            $dest = Join-Path $folder $file
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
            [IO.File]::Copy((Join-Path $work $file), $dest, $false)
        }
        [void][IO.Directory]::CreateDirectory((Join-Path $folder 'dev-accelerator'))
        [IO.File]::WriteAllText((Join-Path $folder 'dev-accelerator\probe.md'), 'DSIG local check')
        $script:probe = $folder
        Write-Host "Cursor folder: $folder"
    }
}

try {
    $work = New-DsigTestTree
    $module = Join-Path $work 'dev-accelerator'
    Invoke-DsigScript 'doctor.ps1' @()
    Assert-DsigCheck 'doctor' (($code -eq 0) -and ((Get-DsigFileCount) -eq 0))
    foreach ($mode in '--dry-run','--audit') {
        Invoke-DsigScript 'install.ps1' @($mode)
        Assert-DsigCheck $mode (($code -eq 0) -and ((Get-DsigFileCount) -eq 0))
    }
    Invoke-DsigScript 'install.ps1' @()
    Assert-DsigCheck 'install 43' (($code -eq 0) -and ((Get-DsigFileCount) -eq 43))
    Invoke-DsigScript 'install.ps1' @()
    Assert-DsigCheck 'idempotence' (($code -eq 0) -and ($output -match 'appliqu\S+ 0'))
    Test-DsigCursorFiles
    $skill = Join-Path $work '.claude\skills\dsig-ci\SKILL.md'
    $bytes = [IO.File]::ReadAllBytes($skill)
    $text = [Text.Encoding]::UTF8.GetString($bytes)
    Assert-DsigCheck 'UTF-8 without BOM, LF' (($bytes[0] -eq 0x2D) -and (-not $text.Contains("`r")))
    [IO.File]::WriteAllText($skill, 'local edit')
    foreach ($scriptName in 'update.ps1','uninstall.ps1') {
        Invoke-DsigScript $scriptName @()
        Assert-DsigCheck "reject $scriptName" (($code -ne 0) -and ([IO.File]::ReadAllText($skill) -eq 'local edit'))
    }
    [IO.File]::WriteAllBytes($skill, $bytes)
    Invoke-DsigScript 'uninstall.ps1' @()
    Assert-DsigCheck 'uninstall' (($code -eq 0) -and ((Get-DsigFileCount) -eq 0))
    Invoke-DsigScript 'update.ps1' @('--rollback')
    Assert-DsigCheck 'rollback' (($code -eq 0) -and ((Get-DsigFileCount) -eq 43))
    Invoke-DsigScript 'uninstall.ps1' @()
    Assert-DsigCheck 'final uninstall' (($code -eq 0) -and ((Get-DsigFileCount) -eq 0))

    $claude = Join-Path $work 'CLAUDE.md'
    $stream = [IO.File]::Open($claude, [IO.FileMode]::CreateNew)
    try { $stream.WriteByte(65) } finally { $stream.Dispose() }
    Invoke-DsigScript 'install.ps1' @()
    $kept = [IO.File]::ReadAllText($claude) -ceq 'A'
    if ($Candidat -eq 'origine') {
        Assert-DsigCheck 'existing CLAUDE.md' (($code -ne 0) -and $kept -and ((Get-DsigFileCount) -eq 1))
    } else {
        Assert-DsigCheck 'existing CLAUDE.md' (($code -eq 0) -and $kept -and ((Get-DsigFileCount) -eq 43))
        Invoke-DsigScript 'uninstall.ps1' @()
        Assert-DsigCheck 'preserve CLAUDE.md' (($code -eq 0) -and ((Get-DsigFileCount) -eq 1) -and
            ([IO.File]::ReadAllText($claude) -ceq 'A'))
        $other = New-DsigTestTree
        Invoke-DsigScript 'install.ps1' @('--target', $other)
        $n = @(Get-ChildItem -LiteralPath $other -Recurse -File -Filter 'SKILL.md').Count
        Assert-DsigCheck 'target skills only' (($code -eq 0) -and ($n -eq 40) -and
            -not (Test-Path -LiteralPath (Join-Path $other 'AGENTS.md')))
        Invoke-DsigScript 'uninstall.ps1' @('--target', $other)
        Assert-DsigCheck 'target cleanup' ($code -eq 0)
    }
    Remove-Item -LiteralPath $claude
} finally {
    $remaining = @()
    foreach ($tree in $trees) {
        git -C $source worktree remove $tree
        if ($LASTEXITCODE -ne 0) { $remaining += $tree }
    }
    if ($remaining.Count) { throw "Inspect retained test worktrees: $remaining" }
}

$os = Get-CimInstance -ClassName Win32_OperatingSystem
[ordered]@{
    revision = $revision
    os = $os.Caption
    build = $os.BuildNumber
    powershell = $PSVersionTable.PSVersion.ToString()
    checks = @($checks)
    cursorFiles = 'verified'
    cursorLoaded = $null
    cursorFolder = $probe
} | ConvertTo-Json
