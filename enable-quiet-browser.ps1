[CmdletBinding()]
param(
    [ValidateSet('edge','chrome')][string]$Browser = 'edge',
    [string]$Profile = 'Default',
    [switch]$Disable,
    [switch]$PrepareOnly
)
$ErrorActionPreference = 'Stop'
if ($Disable -and $PrepareOnly) { throw 'Choose one mode only.' }
$homeDir = $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $homeDir 'runtime.json') -PathType Leaf)) {
    $homeDir = if ($env:AUTO_COMPUTER_HOME) { $env:AUTO_COMPUTER_HOME } else { Join-Path $env:LOCALAPPDATA 'AutoComputer' }
}
$runtime = Get-Content -LiteralPath (Join-Path $homeDir 'runtime.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$script = Join-Path $runtime.skill 'scripts\quiet_bridge.py'
$mode = if ($Disable) { '--disable' } elseif ($PrepareOnly) { '--prepare' } else { '--enable' }
$saved = $env:AUTO_COMPUTER_HOME
try {
    $env:AUTO_COMPUTER_HOME = $homeDir
    & $runtime.python -B -X utf8 $script $mode $Browser --profile $Profile
    if ($LASTEXITCODE -ne 0) { throw 'Auto Computer browser setup failed.' }
} finally {
    $env:AUTO_COMPUTER_HOME = $saved
}
if (-not $Disable -and -not $PrepareOnly) {
    Write-Host "In $Browser (profile $Profile), open $($Browser)://extensions and load the unpacked folder printed above."
    Write-Host 'Already installed? Reload the extension. Within 15 minutes open Auto Computer and allow all websites once, or allow only the current site.'
    Write-Host 'Only one profile can be paired per browser. To unregister run the same command with -Disable.'
}
