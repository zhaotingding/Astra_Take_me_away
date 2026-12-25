using System;
using System.Collections.Generic;
using System.Text;
using System.Runtime.InteropServices;
using System.IO;
using System.Linq;
using System.Threading;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using Screen = System.Windows.Forms.Screen;
using UI = System.Windows.Automation.AutomationElement;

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

// Build once with the installer. The capture process only exchanges frames and
// sampling modes with its parent over redirected pipes.
public static class AstraCapture {
    static readonly string[] PermissionNames = {
        "更改权限", "更改權限", "变更权限", "完全访问",
        "Change permissions", "Change permission mode", "Full access", "Default permissions"
    };
    static readonly Condition Permission = new AndCondition(
        new PropertyCondition(UI.ControlTypeProperty, ControlType.Button),
        new OrCondition(PermissionNames.Select(name => (Condition)new PropertyCondition(
            UI.NameProperty, name, PropertyConditionFlags.IgnoreCase)).ToArray()));
    static readonly Condition Document = new AndCondition(
        new PropertyCondition(UI.ControlTypeProperty, ControlType.Document),
        new PropertyCondition(UI.AutomationIdProperty, "RootWebArea"));
    static readonly Condition Text = new PropertyCondition(UI.ControlTypeProperty, ControlType.Text);
    static readonly Condition Row = new OrCondition(new[] {
        ControlType.Button, ControlType.ComboBox, ControlType.CheckBox, ControlType.Hyperlink,
        ControlType.Edit, ControlType.RadioButton, ControlType.Text, ControlType.SplitButton,
        ControlType.MenuItem, ControlType.Image, ControlType.ProgressBar, ControlType.Slider
    }.Select(type => (Condition)new PropertyCondition(UI.ControlTypeProperty, type)).ToArray());
    static readonly Regex Model = new Regex(
        @"^(?:(?:GPT|Codex)[ -]?\d|o\d(?:[- ]|$)|(?:select|change|choose) model\b|(?:选择|切换|更改|選擇|切換)模型)",
        RegexOptions.IgnoreCase);
    static readonly CacheRequest RowCache = Properties(false);
    static readonly CacheRequest TextCache = Properties(true);

    static CacheRequest Properties(bool text) {
        var cache = new CacheRequest();
        if (text) cache.AutomationElementMode = AutomationElementMode.None;
        cache.Add(UI.NameProperty);
        cache.Add(UI.BoundingRectangleProperty);
        cache.Add(UI.IsOffscreenProperty);
        cache.Add(text ? UI.RuntimeIdProperty : UI.ControlTypeProperty);
        return cache;
    }

    static object[] Composer(UI root) {
        using (RowCache.Activate()) {
            var anchor = root.FindAll(TreeScope.Descendants, Permission).Cast<UI>()
                .Where(el => !el.Cached.IsOffscreen && el.Cached.BoundingRectangle.Height > 0)
                .OrderByDescending(el => el.Cached.BoundingRectangle.Bottom).FirstOrDefault();
            if (anchor == null) return new object[0];
            var permission = anchor.Cached.BoundingRectangle;
            var group = TreeWalker.ControlViewWalker.GetParent(anchor);
            if (group == null) return new object[0];
            var controls = new List<object>();
            foreach (UI element in group.FindAll(TreeScope.Descendants, Row)) {
                var item = element.Cached;
                var b = item.BoundingRectangle;
                if (item.IsOffscreen || b.IsEmpty || b.Width <= 0 || b.Height <= 0 ||
                    b.Bottom <= permission.Top || b.Top >= permission.Bottom) continue;
                string role = "occupied";
                if (item.ControlType == ControlType.Button || item.ControlType == ControlType.ComboBox) {
                    if (PermissionNames.Contains(item.Name, StringComparer.OrdinalIgnoreCase)) role = "permission";
                    else if (Model.IsMatch(item.Name ?? "")) role = "model";
                }
                controls.Add(new { role, bounds = new[] { b.Left, b.Top, b.Right, b.Bottom } });
            }
            return controls.ToArray();
        }
    }

    static object Frame(IntPtr hwnd, IntPtr foreground, uint foregroundPid, uint owner,
                        bool single, bool deep, bool composer) {
        var root = UI.FromHandle(hwnd);
        var rect = root.Current.BoundingRectangle;
        bool active = hwnd == foreground || (owner != 0 && owner == foregroundPid);
        if (!active && single) {
            active = MeterWindow.Uncovered(hwnd, (int)(rect.Left + rect.Width / 2),
                (int)(rect.Top + Math.Max(20, rect.Height - 56)), owner);
        }
        string title = "";
        if (active || single) {
            try {
                var document = root.FindFirst(TreeScope.Descendants, Document);
                if (document != null) {
                    var doc = document.Current;
                    if (!doc.IsOffscreen && doc.BoundingRectangle.Width >= rect.Width * .8 &&
                        doc.BoundingRectangle.Height >= rect.Height * .75) title = doc.Name ?? "";
                }
            } catch (ElementNotAvailableException) { } // A tab can change during a frame.
        }
        var names = new List<string>();
        var headers = new List<string>();
        var keys = new List<string>();
        if (active && (deep || Regex.IsMatch(title, @"^\s*(Codex|ChatGPT)?\s*$", RegexOptions.IgnoreCase))) {
            using (TextCache.Activate()) {
                var nodes = root.FindAll(TreeScope.Descendants, Text);
                for (int i = 0; i < Math.Min(nodes.Count, 2500); i++) {
                    var cur = nodes[i].Cached;
                    if (cur.IsOffscreen || string.IsNullOrEmpty(cur.Name)) continue;
                    names.Add(cur.Name);
                    var b = cur.BoundingRectangle;
                    if (b.X >= rect.X + rect.Width * .16 && b.X < rect.X + rect.Width * .84 && b.Y < rect.Y + 145) {
                        headers.Add(cur.Name);
                        keys.Add(string.Join(".", (int[])nodes[i].GetCachedPropertyValue(UI.RuntimeIdProperty)));
                    }
                }
            }
        }
        var controls = new object[0];
        if (active && composer) {
            try { controls = Composer(root); }
            catch (ElementNotAvailableException) { } // The composer may be remounted while streaming.
        }
        string text = string.Join("\n", names);
        if (text.Length > 200000) text = text.Substring(text.Length - 200000);
        var area = Screen.FromHandle(hwnd).WorkingArea;
        return new {
            hwnd = hwnd.ToInt64(), pid = MeterWindow.ProcessId(hwnd), title = MeterWindow.Title(hwnd),
            document_title = title, text, headers, header_keys = keys, composer_controls = controls,
            lightweight = !active, is_codex = true, work = new[] { area.Left, area.Top, area.Right, area.Bottom },
            x = (int)rect.X, y = (int)rect.Y, width = (int)rect.Width, height = (int)rect.Height
        };
    }

    public static int Run(uint owner, int interval, bool adaptive) {
        try { MeterWindow.SetThreadDpiAwarenessContext(new IntPtr(-4)); }
        catch (EntryPointNotFoundException) { }
        Console.OutputEncoding = new UTF8Encoding(false);
        var json = new JavaScriptSerializer();
        bool deep = !adaptive, composer = true;
        int idle = 0;
        while (true) {
            var foreground = MeterWindow.GetForegroundWindow();
            uint foregroundPid = MeterWindow.ProcessId(foreground);
            var targets = MeterWindow.Windows();
            var visible = targets.Where(h => !MeterWindow.IsIconic(h)).ToArray();
            var frames = new List<object>();
            var failures = new List<string>();
            foreach (IntPtr hwnd in visible) {
                try {
                    frames.Add(Frame(hwnd, foreground, foregroundPid, owner, visible.Length == 1, deep, composer));
                } catch (UnauthorizedAccessException) {
                    failures.Add("access_denied");
                } catch (Exception) {
                    // Never return exception messages, window contents or paths as diagnostics.
                    failures.Add("uia");
                }
            }
            Console.WriteLine(json.Serialize(new {
                at = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(), foreground_hwnd = foreground.ToInt64(),
                foreground_pid = foregroundPid, frames, targets = targets.Length,
                minimized = targets.Length - visible.Length, failures
            }));
            if (adaptive) {
                var mode = Console.ReadLine();
                if (mode == null) return 0;
                deep = mode.Contains("deep");
                composer = mode.Contains("composer");
                idle = visible.Length == 0 ? idle + 1 : 0;
            }
            Thread.Sleep(idle >= 8 ? 1500 : interval);
        }
    }

    [MTAThread]
    public static int Main(string[] args) {
        uint owner;
        if (args.Length != 1 || !uint.TryParse(args[0], out owner)) return 2;
        try { return Run(owner, 650, true); }
        catch (IOException) { return 3; }
        catch (UnauthorizedAccessException) { return 5; }
        catch (Exception) { return 4; }
    }
}
