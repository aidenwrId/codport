<#
.SYNOPSIS
    Builds codport.exe.

.DESCRIPTION
    Installs any missing dependencies, runs the test suite, builds the frozen
    executable with PyInstaller, and smoke-tests the result.

    Tests run before the build on purpose: shipping an executable built from
    code that does not pass its own tests is worse than not shipping one.

.PARAMETER SkipTests
    Build without running the test suite first. Not recommended.

.PARAMETER Clean
    Delete dist\ and build\ before building.

.PARAMETER TestsOnly
    Run the tests and stop.

.EXAMPLE
    .\Build.ps1
    Test, build and smoke-test.

.EXAMPLE
    .\Build.ps1 -Clean
    Full rebuild from scratch.
#>

[CmdletBinding()]
param(
    [switch] $SkipTests,
    [switch] $Clean,
    [switch] $TestsOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Write-Step { param([string] $T) Write-Host "`n== $T" -ForegroundColor Cyan }
function Write-Ok   { param([string] $T) Write-Host "   [ok]   $T" -ForegroundColor Green }
function Write-Err  { param([string] $T) Write-Host "   [FAIL] $T" -ForegroundColor Red }
function Write-Info { param([string] $T) Write-Host "   $T" -ForegroundColor Gray }

# ---------------------------------------------------------------------------

Write-Host ''
Write-Host 'Building COD Universal Map Porting Tool' -ForegroundColor White

Write-Step 'Python'
$python = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $python) { Write-Err 'python is not on PATH'; exit 1 }
$version = (& python --version 2>&1)
Write-Ok "$version at $($python.Source)"

# ---------------------------------------------------------------------------

Write-Step 'Dependencies'
$required = @('PySide6', 'pillow', 'numpy', 'pyinstaller', 'pytest')
$installed = (& python -m pip list --format=freeze 2>$null) -replace '==.*', ''
$missing = @($required | Where-Object { $installed -notcontains $_ })

if ($missing.Count -gt 0) {
    Write-Info "installing: $($missing -join ', ')"
    & python -m pip install --quiet @missing
    if ($LASTEXITCODE -ne 0) { Write-Err 'dependency install failed'; exit 1 }
}
Write-Ok "all present ($($required -join ', '))"

# PyInstaller refuses to run if the obsolete `pathlib` backport is installed;
# it shadows the standard library module.
if ($installed -contains 'pathlib') {
    Write-Info 'removing the obsolete pathlib backport (breaks PyInstaller)'
    & python -m pip uninstall -y pathlib | Out-Null
}

# ---------------------------------------------------------------------------

if (-not $SkipTests) {
    Write-Step 'Tests'
    & python -m pytest tests -q
    if ($LASTEXITCODE -ne 0) {
        Write-Err 'tests failed - not building'
        exit 1
    }
    Write-Ok 'test suite passed'
}

if ($TestsOnly) { Write-Host ''; exit 0 }

# ---------------------------------------------------------------------------

if ($Clean) {
    Write-Step 'Clean'

    # A running codport.exe holds its bundled DLLs open and the delete fails
    # with a bare access-denied that does not say why.
    #
    # It is NOT killed automatically. A conversion takes minutes, and silently
    # destroying one to save a rebuild is a terrible trade -- this script has
    # already done that once by mistake. Report and stop; the user decides.
    $running = @(Get-Process -Name 'codport' -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        Write-Err "$($running.Count) codport.exe process(es) are running"
        foreach ($proc in $running) {
            Write-Info "   PID $($proc.Id), started $($proc.StartTime)"
        }
        Write-Info 'A conversion may be in progress. Close them yourself, then re-run.'
        Write-Info 'To rebuild without deleting anything, run .\Build.ps1 without -Clean.'
        exit 1
    }

    foreach ($d in @('dist', 'build')) {
        if (-not (Test-Path $d)) { continue }
        try {
            Remove-Item $d -Recurse -Force -ErrorAction Stop
            Write-Ok "removed $d\"
        }
        catch {
            Write-Err "could not remove $d\ - a file in it is locked"
            Write-Info $_.Exception.Message
            Write-Info 'Close anything using the built executable (a running'
            Write-Info 'codport.exe, an open Explorer preview, or an antivirus scan)'
            Write-Info 'and run again. Without -Clean, PyInstaller will overwrite in place.'
            exit 1
        }
    }
}

Write-Step 'Build'
Write-Info 'PyInstaller - this takes a minute or two'

$log = 'build_tools\build.log'

# PyInstaller writes its progress to stderr. Under $ErrorActionPreference =
# 'Stop', Windows PowerShell turns each of those lines into a terminating
# NativeCommandError even when the tool succeeds, so stderr has to be demoted
# for the duration of the call. The real success signal is $LASTEXITCODE.
$previousPreference = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    & python -m PyInstaller --noconfirm --clean `
        --distpath dist --workpath build `
        build_tools\codport.spec 2>&1 | Out-File -FilePath $log -Encoding utf8
    $buildExit = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previousPreference
}

if ($buildExit -ne 0) {
    Write-Err "build failed (exit $buildExit) - see $log"
    Get-Content $log -Tail 20 | ForEach-Object { Write-Info $_ }
    exit 1
}

$exe = 'dist\codport\codport.exe'
if (-not (Test-Path $exe)) {
    Write-Err "no executable produced - see $log"
    exit 1
}

$sizeMb = [math]::Round(((Get-ChildItem dist\codport -Recurse -File |
                          Measure-Object -Property Length -Sum).Sum / 1MB), 0)
Write-Ok "$exe  ($sizeMb MB)"

# ---------------------------------------------------------------------------

Write-Step 'Smoke test'

$ErrorActionPreference = 'Continue'

$reported = (& $exe --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) {
    $ErrorActionPreference = 'Stop'
    Write-Err 'executable will not run'
    exit 1
}
Write-Ok $reported

& $exe doctor 2>&1 | Out-Null
# doctor exits non-zero when a required tool is missing, which is a legitimate
# state for a freshly built executable on a machine without OpenAssetTools --
# it is a report, not a build failure.
if ($LASTEXITCODE -eq 0) {
    Write-Ok 'doctor: all required tools present'
}
else {
    Write-Info 'doctor: some tools are missing - run "codport.exe doctor" for details'
}

$ErrorActionPreference = 'Stop'

Write-Host ''
Write-Host 'Done.' -ForegroundColor Green
Write-Info "GUI:  .\$exe"
Write-Info "CLI:  .\$exe convert <source.ff> --project <folder>"
Write-Info "Then: .\Install-ToPlutonium.ps1 -Project <folder>"
Write-Host ''
exit 0
