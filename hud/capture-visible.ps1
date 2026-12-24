param([int]$IntervalMs = 650, [uint32]$OwnerPid = 0, [switch]$Adaptive)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Text;
using System.Runtime.InteropServices;
public static class MeterWindow {
 [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
 [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder text, int size);
 delegate bool EnumProc(IntPtr h, IntPtr p);
 [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc fn, IntPtr p);
 [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder name, int size);
 [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
 [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder path, ref int size);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr process);
 [StructLayout(LayoutKind.Sequential)] struct Point { public int X; public int Y; }
 [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
 [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint flags);

 static bool IsCodex(uint pid) {
  IntPtr process = OpenProcess(0x1000, false, pid);
  if (process == IntPtr.Zero) return false;
  try {
   int length = 32768;
   var buffer = new StringBuilder(length);
   if (!QueryFullProcessImageName(process, 0, buffer, ref length)) return false;
   string path = buffer.ToString().ToLowerInvariant();
   string name = System.IO.Path.GetFileName(path);
   return (name == "codex.exe" || name == "chatgpt.exe") &&
          (path.Contains(@"\openai.codex") || path.Contains(@"\openai\codex\"));
  } finally { CloseHandle(process); }
 }

 public static bool Uncovered(IntPtr hwnd, int x, int y, uint owner) {
  IntPtr hit = GetAncestor(WindowFromPoint(new Point {X=x,Y=y}), 2);
  return hit == hwnd || (owner != 0 && ProcessId(hit) == owner);
 }

 public static IntPtr[] Windows() {
  var result = new List<IntPtr>();
  // Cache only within this enumeration. PIDs can be reused after a restart.
  var matches = new Dictionary<uint,bool>();
  var cls = new StringBuilder(256);
  EnumWindows((h,p)=>{
   if (!IsWindowVisible(h) || GetClassName(h,cls,cls.Capacity)==0 || cls.ToString()!="Chrome_WidgetWin_1")
    return true;
   uint pid = ProcessId(h);
   bool match;
   if (!matches.TryGetValue(pid,out match)) matches[pid] = match = IsCodex(pid);
   if (match) result.Add(h);
   return true;
  },IntPtr.Zero);
  return result.ToArray();
 }
 public static uint ProcessId(IntPtr h) {uint pid;GetWindowThreadProcessId(h,out pid);return pid;}
 public static string Title(IntPtr h) {var b=new StringBuilder(512);GetWindowText(h,b,512);return b.ToString();}
}
'@
try { [void][MeterWindow]::SetThreadDpiAwarenessContext([IntPtr](-4)) } catch [System.Management.Automation.MethodInvocationException] { }
$textCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Text)
$documentCondition = [System.Windows.Automation.AndCondition]::new(
    [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Document),
    [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::AutomationIdProperty,'RootWebArea')
)

# Read the composer's accessibility controls without focusing the editor. Cache
# the small group's properties in one UIA request per window sample.
$nameProperty = [System.Windows.Automation.AutomationElement]::NameProperty
$typeProperty = [System.Windows.Automation.AutomationElement]::ControlTypeProperty
$permissionNames = '更改权限','更改權限','变更权限','完全访问','Change permissions','Change permission mode','Full access','Default permissions'
$permissionConditions = foreach ($name in $permissionNames) {
    [System.Windows.Automation.PropertyCondition]::new($nameProperty, $name, [System.Windows.Automation.PropertyConditionFlags]::IgnoreCase)
}
$permissionCondition = [System.Windows.Automation.AndCondition]::new(
    [System.Windows.Automation.PropertyCondition]::new($typeProperty, [System.Windows.Automation.ControlType]::Button),
    [System.Windows.Automation.OrCondition]::new([System.Windows.Automation.Condition[]]$permissionConditions)
)
$rowTypes = 'Button','ComboBox','CheckBox','Hyperlink','Edit','RadioButton','Text','SplitButton','MenuItem','Image','ProgressBar','Slider'
$rowConditions = foreach ($type in $rowTypes) {
    [System.Windows.Automation.PropertyCondition]::new($typeProperty, [System.Windows.Automation.ControlType]::$type)
}
$rowCondition = [System.Windows.Automation.OrCondition]::new([System.Windows.Automation.Condition[]]$rowConditions)
$rowCache = [System.Windows.Automation.CacheRequest]::new()
$rowCache.Add($nameProperty)
$rowCache.Add($typeProperty)
$rowCache.Add([System.Windows.Automation.AutomationElement]::BoundingRectangleProperty)
$rowCache.Add([System.Windows.Automation.AutomationElement]::IsOffscreenProperty)

$textCache = [System.Windows.Automation.CacheRequest]::new()
$textCache.AutomationElementMode = [System.Windows.Automation.AutomationElementMode]::None
$runtimeIdProperty = [System.Windows.Automation.AutomationElement]::RuntimeIdProperty
$textCache.Add($nameProperty)
$textCache.Add([System.Windows.Automation.AutomationElement]::BoundingRectangleProperty)
$textCache.Add([System.Windows.Automation.AutomationElement]::IsOffscreenProperty)
$textCache.Add($runtimeIdProperty)

function Get-ComposerControls($root) {
    $scope = $rowCache.Activate()
    try { $anchors = @($root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $permissionCondition) | Where-Object { -not $_.Cached.IsOffscreen }) }
    finally { $scope.Dispose() }
    if ($anchors.Count -eq 0) { return }
    # 若页面中临时出现多个同名权限按钮，优先取最靠近底部输入栏的一个
    $anchor = if ($anchors.Count -eq 1) { $anchors[0] } else { $anchors | Sort-Object { $_.Cached.BoundingRectangle.Bottom } -Descending | Select-Object -First 1 }
    $permission = $anchor.Cached.BoundingRectangle
    if ($permission.IsEmpty -or $permission.Height -le 0) { return }
    $group = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($anchor)
    if ($null -eq $group) { return }
    $scope = $rowCache.Activate()
    try { $controls = $group.FindAll([System.Windows.Automation.TreeScope]::Descendants, $rowCondition) }
    finally { $scope.Dispose() }
    foreach ($control in $controls) {
        $item = $control.Cached
        $bounds = $item.BoundingRectangle
        if ($item.IsOffscreen -or $bounds.IsEmpty -or $bounds.Width -le 0 -or $bounds.Height -le 0 -or
            $bounds.Bottom -le $permission.Top -or $bounds.Top -ge $permission.Bottom) { continue }
        $role = 'occupied'
        if ($item.ControlType -in [System.Windows.Automation.ControlType]::Button,[System.Windows.Automation.ControlType]::ComboBox) {
            if ($permissionNames -contains $item.Name) { $role = 'permission' }
            elseif ($item.Name -match '^(?:(?:GPT|Codex)[ -]?\d|o\d(?:[- ]|$)|(?:select|change|choose) model\b|(?:选择|切换|更改|選擇|切換)模型)') { $role = 'model' }
        }
        @{ role=$role; bounds=@($bounds.Left,$bounds.Top,$bounds.Right,$bounds.Bottom) }
    }
}

# 独立运行仍输出完整帧。宿主按需请求下一帧的同名消歧和输入栏控件。
$deep = -not $Adaptive
$needComposer = $true
$idleFrames = 0
while ($true) {
    $frames = @()
    $failures = @()
    $minimized = 0
    try {
        $foreground = [MeterWindow]::GetForegroundWindow()
        $foregroundPid = [MeterWindow]::ProcessId($foreground)
        $targets = [MeterWindow]::Windows()
        $visibleCount = 0
        foreach ($hwnd in $targets) {
            if (-not [MeterWindow]::IsIconic($hwnd)) { $visibleCount++ }
        }
        foreach ($handle in $targets) {
            try {
                if ([MeterWindow]::IsIconic($handle)) { $minimized++; continue }
                $root = [System.Windows.Automation.AutomationElement]::FromHandle($handle)
                $rect = $root.Current.BoundingRectangle
                $documentTitle = ''
                $active = $handle -eq $foreground -or ($OwnerPid -ne 0 -and $OwnerPid -eq $foregroundPid)
                if (-not $active -and $visibleCount -eq 1) {
                    # Match the fallback probe used by RuntimeEngine on a second monitor.
                    $active = [MeterWindow]::Uncovered($handle, [int]($rect.Left + $rect.Width/2),
                                                      [int]($rect.Top + [Math]::Max(20, $rect.Height-56)), $OwnerPid)
                }
                if ($active -or $visibleCount -eq 1) {
                    try {
                        $document = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$documentCondition)
                        if ($null -ne $document) {
                            $doc = $document.Current
                            if (-not $doc.IsOffscreen -and $doc.BoundingRectangle.Width -ge $rect.Width*0.8 -and $doc.BoundingRectangle.Height -ge $rect.Height*0.75) {
                                $documentTitle = $doc.Name
                            }
                        }
                    } catch { $documentTitle = '' }
                }
                $names = [System.Collections.Generic.List[string]]::new()
                $headers = [System.Collections.Generic.List[string]]::new()
                $headerKeys = [System.Collections.Generic.List[string]]::new()
                $composer = @()
                if ($active -and ($deep -or $documentTitle -match '^\s*(Codex|ChatGPT)?\s*$')) {
                    $scope = $textCache.Activate()
                    try { $nodes = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$textCondition) }
                    finally { $scope.Dispose() }
                    for ($i=0; $i -lt [Math]::Min($nodes.Count,2500); $i++) {
                        $cur=$nodes.Item($i).Cached
                        if (-not $cur.IsOffscreen -and $cur.Name) {
                            $names.Add($cur.Name)
                            $nr=$cur.BoundingRectangle
                            if ($nr.X -ge ($rect.X+$rect.Width*0.16) -and $nr.X -lt ($rect.X+$rect.Width*0.84) -and $nr.Y -lt ($rect.Y+145)) {
                                $headers.Add($cur.Name)
                                $headerKeys.Add(($nodes.Item($i).GetCachedPropertyValue($runtimeIdProperty) -join '.'))
                            }
                        }
                    }
                }
                if ($active -and $needComposer) {
                    try { $composer = @(Get-ComposerControls $root) } catch { $composer = @() }
                }
                $text = $names -join "`n"
                if ($text.Length -gt 200000) { $text=$text.Substring($text.Length-200000) }
                $work = [System.Windows.Forms.Screen]::FromHandle($handle).WorkingArea
                $frames += @{ hwnd=$handle.ToInt64(); pid=[MeterWindow]::ProcessId($handle); title=[MeterWindow]::Title($handle); document_title=$documentTitle; text=$text; headers=@($headers); header_keys=@($headerKeys);
                    composer_controls=$composer; lightweight=(-not $active);
                    is_codex=$true; work=@($work.Left,$work.Top,$work.Right,$work.Bottom);
                    x=[int]$rect.X; y=[int]$rect.Y; width=[int]$rect.Width; height=[int]$rect.Height }
            } catch { $failures += $_.Exception.GetType().Name }
        }
        @{ at=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); foreground_hwnd=$foreground.ToInt64(); foreground_pid=$foregroundPid; frames=@($frames); targets=@($targets).Count; minimized=$minimized; failures=@($failures) } | ConvertTo-Json -Depth 7 -Compress
    } catch {
        '{"frames":[],"error":"Windows UI Automation unavailable"}'
    }
    if ($Adaptive) {
        $mode = [Console]::ReadLine()
        if ($null -eq $mode) { break }
        $deep = $mode.Contains('deep')
        $needComposer = $mode.Contains('composer')
        if ($visibleCount -eq 0) { $idleFrames++ } else { $idleFrames = 0 }
    }
    if ($idleFrames -ge 8) { Start-Sleep -Milliseconds 1500 }
    else { Start-Sleep -Milliseconds $IntervalMs }
}
