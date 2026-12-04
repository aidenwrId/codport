<#
.SYNOPSIS
    Installs codport-built maps into Plutonium's Black Ops II storage.

.DESCRIPTION
    Deploys everything a ported map needs, for one project or every project in
    a folder, in a single command:

        mods\<name>\mod.ff          the fastfile
        mods\<name>\images\*.iwi    loose textures
        mods\<name>\scripts\zm\     the translated GSC
        mods\<name>\mod.json        the manifest Plutonium reads

    Loose textures are not optional. Working Black Ops II map mods keep image
    headers inside the fastfile and the pixel data beside it; a fastfile-only
    install unlinks with "Could not find data for image".

    Anything overwritten is backed up first, so re-running this can never lose
    a mod you already had.

.PARAMETER Project
    One or more codport project folders (each containing project.json).

.PARAMETER From
    A folder to scan for project folders. Installs every one it finds.

.PARAMETER Name
    Mod folder name. Only valid with a single project; otherwise each project
    names its own folder.

.PARAMETER NoScripts
    Skip the translated GSC. Assets only.

.PARAMETER GlobalScripts
    Install scripts to storage\t6\scripts\<mode>\ instead of inside the mod.
    They then load for every game, not just this mod. Off by default because
    mod-local is reversible and cannot break your other maps.

.PARAMETER Uninstall
    Remove the named mods instead of installing them.

.PARAMETER List
    Show what is currently installed and exit.

.PARAMETER PlutoniumRoot
    Override the Plutonium t6 storage path.

.EXAMPLE
    .\Install-ToPlutonium.ps1 -Project .\derriese
    Install one ported map.

.EXAMPLE
    .\Install-ToPlutonium.ps1 -From D:\ports
    Install every ported map under D:\ports in one go.

.EXAMPLE
    .\Install-ToPlutonium.ps1 -From D:\ports -WhatIf
    Show exactly what would happen, change nothing.
#>

[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Position = 0)]
    [string[]] $Project,

    [string] $From,
    [string] $Name,

    [switch] $NoScripts,
    [switch] $GlobalScripts,
    [switch] $Uninstall,
    [switch] $List,

    [string] $PlutoniumRoot
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# ---------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------

function Write-Step { param([string] $Text) Write-Host "`n== $Text" -ForegroundColor Cyan }
function Write-Ok   { param([string] $Text) Write-Host "   [ok]   $Text" -ForegroundColor Green }
function Write-Warn { param([string] $Text) Write-Host "   [warn] $Text" -ForegroundColor Yellow }
function Write-Err  { param([string] $Text) Write-Host "   [FAIL] $Text" -ForegroundColor Red }
function Write-Info { param([string] $Text) Write-Host "   $Text" -ForegroundColor Gray }

# ---------------------------------------------------------------------------
# locate Plutonium
# ---------------------------------------------------------------------------

function Resolve-PlutoniumRoot {
    param([string] $Override)

    if ($Override) {
        if (-not (Test-Path $Override)) {
            throw "Plutonium root not found: $Override"
        }
        return (Resolve-Path $Override).Path
    }

    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Plutonium\storage\t6'),
        (Join-Path $env:APPDATA      'Plutonium\storage\t6')
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return (Resolve-Path $c).Path }
    }

    throw ("Plutonium's Black Ops II storage was not found. Looked in:`n  " +
           ($candidates -join "`n  ") +
           "`nRun Plutonium once, or pass -PlutoniumRoot.")
}

# ---------------------------------------------------------------------------
# project discovery
# ---------------------------------------------------------------------------

function Get-CodportProjects {
    param([string[]] $Paths, [string] $ScanRoot)

    $found = New-Object System.Collections.Generic.List[string]

    foreach ($p in @($Paths)) {
        if (-not $p) { continue }
        if (-not (Test-Path $p)) { Write-Warn "not found, skipping: $p"; continue }
        $full = (Resolve-Path $p).Path
        if (Test-Path (Join-Path $full 'project.json')) {
            $found.Add($full)
        }
        else {
            Write-Warn "not a codport project (no project.json): $full"
        }
    }

    if ($ScanRoot) {
        if (-not (Test-Path $ScanRoot)) { throw "-From folder not found: $ScanRoot" }
        $root = (Resolve-Path $ScanRoot).Path

        # The scan root may itself be a project.
        if (Test-Path (Join-Path $root 'project.json')) { $found.Add($root) }

        Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue | ForEach-Object {
            if (Test-Path (Join-Path $_.FullName 'project.json')) {
                $found.Add($_.FullName)
            }
        }
    }

    return ($found | Select-Object -Unique)
}

function Read-ProjectInfo {
    param([string] $ProjectPath)

    $configPath = Join-Path $ProjectPath 'project.json'
    $config = Get-Content $configPath -Raw | ConvertFrom-Json

    $mapName = ''
    $mapType = ''
    $zoneName = 'mod'
    if ($config.PSObject.Properties.Name -contains 'source') {
        if ($config.source.PSObject.Properties.Name -contains 'map')      { $mapName = $config.source.map }
        if ($config.source.PSObject.Properties.Name -contains 'map_type') { $mapType = $config.source.map_type }
    }
    if ($config.PSObject.Properties.Name -contains 'build') {
        if ($config.build.PSObject.Properties.Name -contains 'zone_name') { $zoneName = $config.build.zone_name }
    }

    $packageAs = 'mod'
    if ($config.PSObject.Properties.Name -contains 'build') {
        if ($config.build.PSObject.Properties.Name -contains 'package_as') {
            $packageAs = $config.build.package_as
        }
    }

    $modName = $mapName
    if (-not $modName) { $modName = $config.name }
    if (-not $modName) { $modName = Split-Path $ProjectPath -Leaf }

    # Plutonium mod folders live on disk; keep the name filesystem-safe.
    $modName = ($modName -replace '[^A-Za-z0-9_\-]', '_')

    $mode = 'zm'
    if ($mapType -eq 'multiplayer') { $mode = 'mp' }
    elseif ($mapType -eq 'campaign') { $mode = 'sp' }

    # A usermap's fastfile is named after the MAP and lives in usermaps\; a mod
    # is always "mod.ff" under mods\. The engine looks in different places for
    # each, so this decides the whole install layout.
    $effectiveZone = $zoneName
    if ($packageAs -eq 'usermap' -and $mapName) { $effectiveZone = $mapName }

    [pscustomobject]@{
        Path       = $ProjectPath
        ModName    = $modName
        MapName    = $mapName
        MapType    = $mapType
        Mode       = $mode
        PackageAs  = $packageAs
        ZoneName   = $effectiveZone
        Fastfile   = Join-Path $ProjectPath "bo2\zone_out\$effectiveZone\$effectiveZone.ff"
        Textures   = Join-Path $ProjectPath 'bo2\textures'
        ZoneImages = Join-Path $ProjectPath "bo2\zone_raw\$effectiveZone\images"
        ScriptRoot = Join-Path $ProjectPath "bo2\zone_raw\$effectiveZone\maps"
        Adapters   = Join-Path $ProjectPath 'bo2\scripts'
        Reports    = Join-Path $ProjectPath 'reports'
    }
}

# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------

function Test-ProjectBuilt {
    param([psobject] $Info)

    if (-not (Test-Path $Info.Fastfile)) {
        Write-Err "$($Info.ModName): no fastfile at $($Info.Fastfile)"
        Write-Info "Build it first:  codport.exe convert <source> --project `"$($Info.Path)`""
        return $false
    }

    # A fastfile embeds the zone name it was built under, and the engine looks
    # for it by a name that depends on how it is packaged. A mismatch means the
    # fastfile is simply never found.
    if ($Info.PackageAs -eq 'usermap') {
        if ($Info.ZoneName -ne $Info.MapName) {
            Write-Err "$($Info.ModName): usermap zone is '$($Info.ZoneName)' but the map is '$($Info.MapName)'"
            Write-Info "A usermap's fastfile must be named after the map; the engine"
            Write-Info "requests it by map name when loading that map."
            return $false
        }
    }
    elseif ($Info.ZoneName -ne 'mod') {
        Write-Err "$($Info.ModName): built as zone '$($Info.ZoneName)', not 'mod'"
        Write-Info "Plutonium loads mods\<folder>\mod.ff and requests the fastfile 'mod'."
        Write-Info "A mismatch black-screens the game. Rebuild with the zone name 'mod'."
        return $false
    }

    return $true
}

function Get-PortFidelity {
    param([psobject] $Info)

    $path = Join-Path $Info.Reports 'fidelity.json'
    if (-not (Test-Path $path)) { return $null }
    try { return (Get-Content $path -Raw | ConvertFrom-Json) } catch { return $null }
}

# ---------------------------------------------------------------------------
# install
# ---------------------------------------------------------------------------

function Backup-Existing {
    param([string] $Target)

    if (-not (Test-Path $Target)) { return }

    $stamp  = Get-Date -Format 'yyyyMMdd-HHmmss'
    $backup = "$Target.bak-$stamp"
    if ($PSCmdlet.ShouldProcess($Target, "back up to $(Split-Path $backup -Leaf)")) {
        Move-Item -LiteralPath $Target -Destination $backup -Force
        Write-Info "backed up existing -> $(Split-Path $backup -Leaf)"

        # Keep the five newest and send older ones to the Recycle Bin, never a
        # permanent delete: the user empties the bin themselves (2026-09-27; this
        # used to keep 3 and Remove-Item the rest, which lost pre-v64/v65/v71).
        $keep = 5
        $old = @(Get-ChildItem -LiteralPath (Split-Path $Target -Parent) `
                               -Filter "$(Split-Path $Target -Leaf).bak-*" `
                               -ErrorAction SilentlyContinue |
                 Sort-Object LastWriteTime -Descending | Select-Object -Skip $keep)
        if ($old.Count -gt 0) {
            Add-Type -AssemblyName Microsoft.VisualBasic
            foreach ($file in $old) {
                [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile(
                    $file.FullName,
                    [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
                    [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin)
            }
            Write-Info "moved $($old.Count) older backup(s) to the Recycle Bin, keeping $keep"
        }
    }
}

function Copy-IntoMod {
    param(
        [string] $Source,
        [string] $Destination,
        [string] $Filter = '*',
        [string] $Label
    )

    if (-not (Test-Path $Source)) { return 0 }

    $files = @(Get-ChildItem -Path $Source -Filter $Filter -File -ErrorAction SilentlyContinue)
    if ($files.Count -eq 0) { return 0 }

    if ($PSCmdlet.ShouldProcess($Destination, "copy $($files.Count) $Label")) {
        if (-not (Test-Path $Destination)) {
            New-Item -ItemType Directory -Path $Destination -Force | Out-Null
        }
        foreach ($f in $files) {
            Copy-Item -LiteralPath $f.FullName -Destination $Destination -Force
        }
    }
    return $files.Count
}


function Install-CompanionMod {
    <#
        Plutonium refuses to load custom maps unless a mod is active --
        "a mod is needed for custom maps". That applies to every custom map,
        not just ported ones, so installing a usermap without also providing
        something for fs_game to point at produces a map that cannot be loaded.

        One tiny shared mod satisfies it for every map codport installs.
    #>
    param([string] $Root)

    $source = Join-Path $PSScriptRoot 'tools\companion\mod.ff'
    if (-not (Test-Path $source)) {
        Write-Warn 'companion mod not found in tools\companion; custom maps will'
        Write-Info 'refuse to load with "a mod is needed for custom maps"'
        return $null
    }

    $modDir = Join-Path $Root 'mods\codport_maps'
    $target = Join-Path $modDir 'mod.ff'

    if ($PSCmdlet.ShouldProcess($modDir, 'install the map-enabler mod')) {
        New-Item -ItemType Directory -Path $modDir -Force | Out-Null

        # Do NOT clobber a generated registry mod with the bare stub. The
        # registry carries every ported map's loading screen, which has to live
        # here rather than in the map: the engine asks for loadscreen_<map>
        # before it opens the map's own fastfile. The stub is only a fallback
        # for when no registry has been built yet.
        $existing = if (Test-Path $target) { (Get-Item $target).Length } else { 0 }
        $stub = (Get-Item $source).Length
        if ($existing -gt $stub) {
            Write-Info "keeping the generated registry mod ($existing bytes)"
        }
        else {
            Copy-Item -LiteralPath $source -Destination $target -Force
        }

        $manifest = [ordered]@{
            name        = 'codport maps'
            author      = 'codport'
            description = 'Map porter project by aidenwrld'
            version     = '1.0'
        }
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText(
            (Join-Path $modDir 'mod.json'), ($manifest | ConvertTo-Json), $utf8NoBom
        )
    }

    Write-Ok 'companion mod installed: mods\codport_maps'
    return 'codport_maps'
}


function Install-LobbyOptions {
    # The ported maps' start-of-game options (weapons BO1/BO2, Double Tap 1.0/2.0) in Plutonium's
    # private zombies lobby, beside Starting Round: one marked block in Plutonium's own lobby Lua
    # (codport/bo2/lobby_options.py). Idempotent; the original is backed up once.
    param([string] $Root)
    $lua = Join-Path $Root 'raw\ui_mp\t6\menus\privategamelobby_project.lua'
    $block = Join-Path $PSScriptRoot 'tools\lobby_options\codport_lobby_options.lua'
    if (-not (Test-Path $lua) -or -not (Test-Path $block)) { Write-Warn "lobby options not added (Plutonium's lobby file or the block is missing)"; return $false }
    $text = [System.IO.File]::ReadAllText($lua)
    $blockText = [System.IO.File]::ReadAllText($block)
    if ($text.Contains($blockText)) { Write-Ok 'lobby options already present'; return $true }
    $start = $text.IndexOf('-- codport lobby options')
    if ($start -ge 0) {
        # An older block: swap it for the current one in place.
        $endMarker = "-- codport lobby options end`n"
        $end = $text.IndexOf($endMarker, $start)
        if ($end -ge 0) {
            $new = $text.Substring(0, $start) + $blockText + $text.Substring($end + $endMarker.Length)
            [System.IO.File]::WriteAllText($lua, $new, (New-Object System.Text.UTF8Encoding($false)))
            Write-Ok 'lobby options updated'
            return $true
        }
    }
    $anchor = 'CoD.PrivateGameLobby.ButtonPrompt_TeamPrev = function'
    $at = $text.IndexOf($anchor)
    if ($at -lt 0) { Write-Warn "lobby options not added: Plutonium's lobby file has changed"; return $false }
    Copy-Item $lua ($lua + '.bak-pre-codport-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $new = $text.Substring(0, $at) + [System.IO.File]::ReadAllText($block) + $text.Substring($at)
    [System.IO.File]::WriteAllText($lua, $new, (New-Object System.Text.UTF8Encoding($false)))
    Write-Ok 'lobby options added (WEAPONS / DOUBLE TAP)'
    return $true
}

function New-Result {
    <#
        Every result carries the same properties, successful or not.
        Format-Table takes its columns from the first object it sees, so a
        failure arriving first would otherwise hide Fidelity and Mode for the
        whole table.
    #>
    param(
        [string] $Mod,
        [bool]   $Ok,
        [string] $Detail,
        [string] $Mode      = '',
        [string] $Fidelity  = 'n/a',
        [string] $PackageAs = 'mod'
    )

    [pscustomobject]@{
        Mod       = $Mod
        Ok        = $Ok
        Fidelity  = $Fidelity
        Mode      = $Mode
        PackageAs = $PackageAs
        Detail    = $Detail
    }
}

function Install-Project {
    param([psobject] $Info, [string] $Root, [string] $OverrideName)

    $modName = $Info.ModName
    if ($OverrideName) { $modName = $OverrideName }

    Write-Step "$modName  ($($Info.MapName), $($Info.MapType))"

    if (-not (Test-ProjectBuilt -Info $Info)) {
        return New-Result -Mod $modName -Ok $false -Detail 'not built' `
                          -Mode $Info.Mode -PackageAs $Info.PackageAs
    }

    # A usermap goes to usermaps\<map>\<map>.ff and is a selectable MAP; a mod
    # goes to mods\<folder>\mod.ff and is an asset overlay. The engine looks in
    # different places for each.
    $isUsermap = $Info.PackageAs -eq 'usermap'

    if ($isUsermap) {
        $modName = $Info.MapName
        $modDir = Join-Path $Root "usermaps\$modName"
        $fastfileName = "$modName.ff"
        Install-CompanionMod -Root $Root | Out-Null
        Install-LobbyOptions -Root $Root | Out-Null
    }
    else {
        $modDir = Join-Path $Root "mods\$modName"
        $fastfileName = 'mod.ff'
    }

    if ($PSCmdlet.ShouldProcess($modDir, 'create target folder')) {
        New-Item -ItemType Directory -Path $modDir -Force | Out-Null
    }

    # ---- fastfile --------------------------------------------------------
    $targetFf = Join-Path $modDir $fastfileName
    Backup-Existing -Target $targetFf
    if ($PSCmdlet.ShouldProcess($targetFf, 'install fastfile')) {
        Copy-Item -LiteralPath $Info.Fastfile -Destination $targetFf -Force
    }
    $sizeMb = [math]::Round((Get-Item $Info.Fastfile).Length / 1MB, 2)
    Write-Ok "$fastfileName  ($sizeMb MB)"

    # ---- loose textures --------------------------------------------------
    # The fastfile carries image headers; the pixel data must sit beside it.
    #
    # zone_raw\<zone>\images is what the fastfile was linked against, so it is
    # the only directory guaranteed to hold a file for every image header in
    # it. bo2\textures is written by an earlier stage and can lag behind -- it
    # missed the minimap and loading screen entirely, leaving headers in the
    # fastfile with no pixels beside them and no error anywhere to say so.
    $imageSource = $Info.ZoneImages
    if (-not (Test-Path $imageSource)) { $imageSource = $Info.Textures }

    $imageCount = Copy-IntoMod -Source $imageSource `
                               -Destination (Join-Path $modDir 'images') `
                               -Filter '*.iwi' -Label 'textures'
    if ($imageCount -gt 0) {
        Write-Ok "images\  ($imageCount .iwi)"
    }
    else {
        Write-Warn "no loose .iwi found - textures may fail to load in game"
    }

    # ---- sound banks -----------------------------------------------------
    # The linker writes each soundbank asset's <bank>.sabl / <bank>.sabs next to
    # the fastfile it builds; the fastfile only names them. They go beside the
    # fastfile, in the map's own folder: Plutonium r5346 hooks the bank path
    # (t6zm.exe 0x5cb520 -> its 0x12c049a0) and looks for <zone>.<language>.sabs
    # in <fs_game>\, usermaps\<map>\ and zone\ -- never a sound\ subfolder. Banks
    # installed to <map>\sound\ (zombie_coast, 2026-09-19..24) failed with
    # "sound bank failed to load zmb_coast.all. You have a build problem."
    $bankDir = Split-Path -Parent $Info.Fastfile
    $bankCount = (Copy-IntoMod -Source $bankDir -Destination $modDir `
                               -Filter '*.sabl' -Label 'sound banks') +
                 (Copy-IntoMod -Source $bankDir -Destination $modDir `
                               -Filter '*.sabs' -Label 'sound banks')
    if ($bankCount -gt 0) {
        Write-Ok "$bankCount sound bank files beside the fastfile"
    }

    # ---- scripts ---------------------------------------------------------
    #
    # A usermap's scripts are already compiled INTO its fastfile as
    # `rawfile, maps/mp/*`. Plutonium's scripts\ folder is a different
    # mechanism: it auto-loads every .gsc it finds and calls main()/init() on
    # each, so dropping a map's helper libraries there makes the game fail with
    # "Unresolved external: main" for any file that is not an entry point.
    # Installing them loose is both duplicate and wrong.
    $scriptCount = 0
    $scriptNote = ''
    if ($isUsermap) {
        # Report what the fastfile actually carries. Counting loose files here
        # would print "0 scripts" for a map whose scripts all shipped correctly.
        $embedded = 0
        $zoneSrc = Join-Path $Info.Path "bo2\zone_source\$($Info.ZoneName).zone"
        if (Test-Path $zoneSrc) {
            $embedded = @(Get-Content $zoneSrc |
                Where-Object { $_ -match '^\s*script\s*,' }).Count
        }
        $scriptNote = "$embedded embedded"
        Write-Info "$embedded compiled script(s) embedded in the map fastfile; none installed loose"
    }
    elseif (-not $NoScripts) {
        if ($GlobalScripts) {
            $scriptDest = Join-Path $Root "scripts\$($Info.Mode)\$modName"
        }
        else {
            $scriptDest = Join-Path $modDir "scripts\$($Info.Mode)"
        }

        if (Test-Path $Info.ScriptRoot) {
            $gsc = @(Get-ChildItem -Path $Info.ScriptRoot -Filter '*.gsc' -File -Recurse -ErrorAction SilentlyContinue)
            if ($gsc.Count -gt 0 -and $PSCmdlet.ShouldProcess($scriptDest, "install $($gsc.Count) scripts")) {
                if (-not (Test-Path $scriptDest)) {
                    New-Item -ItemType Directory -Path $scriptDest -Force | Out-Null
                }
                foreach ($f in $gsc) {
                    Copy-Item -LiteralPath $f.FullName -Destination $scriptDest -Force
                }
            }
            $scriptCount += $gsc.Count
        }

        # The behaviour-adapter stub is where entities with no Black Ops II
        # equivalent are wired up by hand, so it ships with the scripts.
        $scriptCount += (Copy-IntoMod -Source $Info.Adapters -Destination $scriptDest `
                                      -Filter '*.gsc' -Label 'adapter stubs')

        if ($scriptCount -gt 0) {
            $where = 'mod-local'
            if ($GlobalScripts) { $where = 'GLOBAL - loads for every game' }
            Write-Ok "scripts\$($Info.Mode)\  ($scriptCount .gsc, $where)"
        }
    }

    # ---- manifest --------------------------------------------------------
    $fidelity = Get-PortFidelity -Info $Info
    $description = "Ported to Black Ops II with codport."
    if ($fidelity) {
        $description = ("Ported from $($Info.MapName) with codport. " +
                        "Port fidelity $($fidelity.overall_percent).")
    }

    $manifest = [ordered]@{
        name        = $Info.MapName
        author      = 'codport'
        description = $description
        version     = '1.0'
    }
    if (-not $manifest.name) { $manifest.name = $modName }

    $manifestPath = Join-Path $modDir 'mod.json'
    if ($isUsermap) {
        # usermaps are discovered by folder name; mod.json is a mod concept.
        Write-Ok "installed as a usermap (selectable map, not a mod overlay)"
    }
    elseif ($PSCmdlet.ShouldProcess($manifestPath, 'write manifest')) {
        # Must be UTF-8 *without* a BOM. Windows PowerShell's -Encoding UTF8
        # writes one, and a leading BOM makes the file start with a character
        # that is not '{', which strict JSON parsers reject.
        $json = $manifest | ConvertTo-Json
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($manifestPath, $json, $utf8NoBom)
        Write-Ok 'mod.json'
    }

    if ($fidelity -and -not $fidelity.complete) {
        Write-Warn "this port has unresolved problems - see $($Info.Reports)\findings.json"
    }

    $score = 'n/a'
    if ($fidelity) { $score = $fidelity.overall_percent }

    New-Result -Mod $modName -Ok $true -Mode $Info.Mode -Fidelity $score `
               -PackageAs $Info.PackageAs `
               -Detail "$sizeMb MB, $imageCount textures, $(if ($scriptNote) { $scriptNote } else { "$scriptCount loose" }) scripts"
}

function Uninstall-Project {
    param([string] $ModName, [string] $Root)

    $modDir = Join-Path $Root "mods\$ModName"
    if (-not (Test-Path $modDir)) {
        Write-Warn "$ModName is not installed"
        return
    }

    if ($PSCmdlet.ShouldProcess($modDir, 'remove mod')) {
        Remove-Item -LiteralPath $modDir -Recurse -Force
        Write-Ok "removed $ModName"
    }
}

function Show-Installed {
    param([string] $Root)

    $modsDir = Join-Path $Root 'mods'
    if (-not (Test-Path $modsDir)) { Write-Warn 'no mods folder'; return }

    Write-Step 'Installed mods'
    Get-ChildItem -Path $modsDir -Directory | ForEach-Object {
        $ff       = Join-Path $_.FullName 'mod.ff'
        $hasFf    = Test-Path $ff
        $images   = Join-Path $_.FullName 'images'
        $imgCount = 0
        if (Test-Path $images) {
            $imgCount = @(Get-ChildItem $images -Filter '*.iwi' -File -ErrorAction SilentlyContinue).Count
        }

        $size = ''
        if ($hasFf) { $size = "$([math]::Round((Get-Item $ff).Length / 1MB, 2)) MB" }

        [pscustomobject]@{
            Mod      = $_.Name
            Fastfile = $(if ($hasFf) { $size } else { 'MISSING' })
            Textures = $imgCount
        }
    } | Format-Table -AutoSize
}

# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

Write-Host ''
Write-Host 'codport -> Plutonium installer' -ForegroundColor White

$root = Resolve-PlutoniumRoot -Override $PlutoniumRoot
Write-Info "Plutonium t6 storage: $root"

if ($List) {
    Show-Installed -Root $root
    return
}

if (-not $Project -and -not $From) {
    # Default to the current directory, which is the common case right after a
    # conversion.
    $Project = @('.')
}

$projects = @(Get-CodportProjects -Paths $Project -ScanRoot $From)

if ($projects.Count -eq 0) {
    Write-Err 'no codport projects found'
    Write-Info 'Pass -Project <folder>, or -From <folder> to scan for several.'
    exit 1
}

if ($Name -and $projects.Count -gt 1) {
    Write-Err "-Name cannot be used with $($projects.Count) projects; each names its own folder"
    exit 2
}

Write-Info "found $($projects.Count) project(s)"

$infos = @($projects | ForEach-Object { Read-ProjectInfo -ProjectPath $_ })

# Two projects of the same source map produce the same mod name, and installing
# both would silently overwrite one with the other -- the kind of data loss you
# only notice later. Refuse instead, and say which projects collided.
if (-not $Uninstall -and -not $Name) {
    $collisions = @($infos | Group-Object ModName | Where-Object { $_.Count -gt 1 })
    if ($collisions.Count -gt 0) {
        Write-Host ''
        foreach ($c in $collisions) {
            Write-Err "$($c.Count) projects would both install as mod '$($c.Name)':"
            foreach ($i in $c.Group) { Write-Info "   $($i.Path)" }
        }
        Write-Host ''
        Write-Info 'Installing them would overwrite one with the other. Either:'
        Write-Info '  - install them one at a time with -Project <folder> -Name <distinct-name>, or'
        Write-Info '  - remove the stale project folders so only the one you want remains.'
        exit 2
    }
}

$results = New-Object System.Collections.Generic.List[psobject]

foreach ($info in $infos) {

    if ($Uninstall) {
        $modName = $info.ModName
        if ($Name) { $modName = $Name }
        Uninstall-Project -ModName $modName -Root $root
        continue
    }

    try {
        $results.Add((Install-Project -Info $info -Root $root -OverrideName $Name))
    }
    catch {
        Write-Err "$($info.ModName): $($_.Exception.Message)"
        $results.Add((New-Result -Mod $info.ModName -Ok $false -Mode $info.Mode `
                                 -Detail $_.Exception.Message))
    }
}

if ($Uninstall) { Write-Host ''; return }

# ---- summary --------------------------------------------------------------

Write-Step 'Summary'
$results | Format-Table -AutoSize

$installed = @($results | Where-Object { $_.Ok })
$failed    = @($results | Where-Object { -not $_.Ok })

if ($installed.Count -gt 0) {
    Write-Host ''
    $maps = @($installed | Where-Object { $_.PackageAs -eq 'usermap' })
    $mods = @($installed | Where-Object { $_.PackageAs -ne 'usermap' })

    if ($maps.Count -gt 0) {
        Write-Host 'To play the map(s):' -ForegroundColor White
        Write-Info '1. In the Plutonium launcher, set the Mod dropdown to  codport maps'
        Write-Info '   (or launch with  +set fs_game mods/codport_maps )'
        Write-Info '   Plutonium refuses to load ANY custom map without a mod active.'
        Write-Info '2. Launch Black Ops II, open the console (~) and load the map:'
        Write-Host ''
        foreach ($r in $maps) {
            Write-Info "      /devmap $($r.Mod)          [$($r.Mode), fidelity $($r.Fidelity)]"
        }
        Write-Host ''
        Write-Info 'These are real maps with compiled world assets, installed under'
        Write-Info 'usermaps\ - not mod overlays.'
    }

    if ($mods.Count -gt 0) {
        Write-Host ''
        Write-Host 'To load the mod(s):' -ForegroundColor White
        Write-Info 'Plutonium launcher -> set the Mod dropdown, or +set fs_game mods/<name>'
        foreach ($r in $mods) {
            Write-Info "   $($r.Mod)   ->   +set fs_game mods/$($r.Mod)      [$($r.Mode), fidelity $($r.Fidelity)]"
        }
    }

    Write-Host ''
    Write-Warn 'The map is not finished, in these specific ways.'
    Write-Info 'The architecture IS the original: the source GfxWorld is decoded and'
    Write-Info 'its own surfaces are compiled into the world, with the map''s own'
    Write-Info 'lightmap and lightmap UVs, and its own convex collision brushes, so'
    Write-Info 'brush-built walls are solid, and the props the world itself places are'
    Write-Info 'placed at their own positions, orientations, scales and cull distances,'
    Write-Info 'under a real AABB tree so they cull in groups. The map''s baked light'
    Write-Info 'grid is carried too, so a prop is lit by the light where it stands.'
    Write-Info 'What is still missing is DIRECTIONAL grid shading (Black Ops does not'
    Write-Info 'record which way its 56 radiance samples point, so only their average'
    Write-Info 'survives -- props get the right amount of light, not yet from the right'
    Write-Info 'side), PORTALS -- there is still one cell, so world surfaces are'
    Write-Info 'frustum-culled but never occluded -- and per-side surface types, so'
    Write-Info 'footsteps and penetration are generic.'
    Write-Info 'See docs\WORLD_PORTING.md.'
}

if ($failed.Count -gt 0) {
    Write-Host ''
    Write-Err "$($failed.Count) project(s) failed"
    exit 1
}

Write-Host ''
exit 0
