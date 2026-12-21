# Windows PowerShell 5.1+ / PowerShell 7
[CmdletBinding()]
param(
    [string]$NodeExe,
    [switch]$Offline
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root 'dubias'

# Only rebuild dependencies in a source checkout. Do not touch the installed HUD.
if (-not (Test-Path -LiteralPath (Join-Path $root '.git')) -or
    -not (Test-Path -LiteralPath (Join-Path $target 'package-lock.json') -PathType Leaf)) {
    throw 'Run this script from a checkout of codex-usage-meter-astra.'
}
foreach ($folder in @($target, (Join-Path $target 'node_modules'))) {
    if ((Test-Path -LiteralPath $folder) -and (Get-Item -LiteralPath $folder -Force).LinkType) {
        throw "Refusing to replace a linked dependency directory: $folder"
    }
}

# Use a matching Node and npm pair without changing the global nvm selection.
if (-not $NodeExe -and $env:NVM_HOME) {
    $candidate = Join-Path $env:NVM_HOME 'v24.11.1/node.exe'
    if (Test-Path -LiteralPath $candidate -PathType Leaf) { $NodeExe = $candidate }
}
if (-not $NodeExe) { $NodeExe = (Get-Command node.exe -CommandType Application).Source }
$NodeExe = (Resolve-Path -LiteralPath $NodeExe).Path
$npm = Join-Path (Split-Path -Parent $NodeExe) 'node_modules/npm/bin/npm-cli.js'
$major = & $NodeExe -p 'parseInt(process.versions.node,10)'
if ($LASTEXITCODE -ne 0 -or [int]$major -lt 22 -or -not (Test-Path -LiteralPath $npm -PathType Leaf)) {
    throw 'Pass -NodeExe with the path to Node.js 22+ including npm.'
}

Push-Location -LiteralPath $root
try {
    $options = @('ci', '--prefix', 'dubias', '--ignore-scripts', '--no-audit', '--no-fund')
    if ($Offline) { $options += '--offline' }
    & $NodeExe $npm @options
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed. The Codex patch has not been applied.' }

    # A clean npm restore replaces the patched CLI, so apply the tracked patch every time.
    git apply --directory=dubias/node_modules/lmfpd dubias/lmfpd-codex.patch
    if ($LASTEXITCODE -ne 0) { throw 'Dubias changed. Check the lock file and port the Codex patch.' }
    $runtime = Join-Path $target 'node.exe'
    Copy-Item -LiteralPath $NodeExe -Destination $runtime -Force
    & $runtime 'dubias/node_modules/lmfpd/bin/fpd.js' --no-update-check --help | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Dubias CLI startup failed.' }
    Write-Output 'Dubias is ready. No model requests were sent.'
} finally {
    Pop-Location
}
