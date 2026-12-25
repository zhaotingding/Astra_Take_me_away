param([int]$IntervalMs = 650, [uint32]$OwnerPid = 0, [switch]$Adaptive)
# 仅供源码运行。安装版直接启动构建时编译的 AstraCapture.exe。
$ErrorActionPreference = 'Stop'
$refs = 'System.Core','System.Drawing','System.Windows.Forms','System.Web.Extensions','WindowsBase','UIAutomationTypes','UIAutomationClient'
Add-Type -Path (Join-Path $PSScriptRoot 'AstraCapture.cs') -ReferencedAssemblies $refs
exit [AstraCapture]::Run($OwnerPid, $IntervalMs, $Adaptive.IsPresent)
