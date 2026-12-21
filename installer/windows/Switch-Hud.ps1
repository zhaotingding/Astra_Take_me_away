param([Parameter(Mandatory=$true)][ValidateSet('Enable','Restore')][string]$Mode)
$ErrorActionPreference = 'Stop'
$homePath = Split-Path -Parent $PSScriptRoot
$settings = Join-Path $homePath 'config.json'
$original = Join-Path $PSScriptRoot 'original-hud.json'
$addon = Join-Path $PSScriptRoot 'hud'
$cfg = Get-Content -LiteralPath $settings -Encoding UTF8 -Raw | ConvertFrom-Json
$prior = Get-Content -LiteralPath $original -Encoding UTF8 -Raw | ConvertFrom-Json
if ($cfg.plugin_root -ne $addon -and $cfg.plugin_root -ne $prior.plugin_root) {
    throw 'The original HUD has changed. The new version was left untouched.'
}
if ($Mode -eq 'Enable') {
    foreach ($item in @('hud/widget.py','hud/astra_panel.py','hud/auto_probe.py','hud/turn_stats.py','hud/context_mix.py','dubias/node.exe','dubias/node_modules/lmfpd/bin/fpd.js')) {
        if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $item) -PathType Leaf)) {throw "Missing $item"}
    }
    $cfg.plugin_root = $addon
    $cfg.version = (Get-Content -LiteralPath (Join-Path $addon 'plugin.json') -Raw -Encoding UTF8 | ConvertFrom-Json).version
} else {
    $cfg.plugin_root = $prior.plugin_root
    $cfg.version = $prior.version
}
if (-not (Test-Path -LiteralPath (Join-Path $cfg.plugin_root 'widget.py') -PathType Leaf)) {
    throw 'The selected HUD is not available. Current settings were kept.'
}
# Change only the two fields observed by the existing user-owned supervisor.
$json = $cfg | ConvertTo-Json -Depth 12
$pending = Join-Path $homePath ('hud-config-' + [guid]::NewGuid().ToString('N') + '.tmp')
[IO.File]::WriteAllText($pending, $json, (New-Object Text.UTF8Encoding($false)))
[IO.File]::Replace($pending, $settings, (Join-Path $PSScriptRoot 'previous-config.json'))
Write-Output ("Selected HUD " + $cfg.version)
