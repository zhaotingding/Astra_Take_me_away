using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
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
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder text, int size);
    delegate bool EnumProc(IntPtr h, IntPtr p);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc fn, IntPtr p);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder name, int size);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder path, ref int size);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr process);
    [StructLayout(LayoutKind.Sequential)] struct Point { public int X; public int Y; }
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint flags);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint cmd);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int index);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out Rect rect);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int attr, out int value, int size);

    // A portable installation can still be unpacking when the window appears.
    static readonly Dictionary<string, long> PathCache = new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
    static readonly Dictionary<uint, string> Images = new Dictionary<uint, string>();
    public static string Image(uint pid) {
        string image;
        return Images.TryGetValue(pid, out image) ? image : null;
    }
    static readonly Regex ManifestIdentity = new Regex(
        @"<Identity\b[^>]*\bName\s*=\s*""OpenAI\.Codex""",
        RegexOptions.IgnoreCase | RegexOptions.Compiled);

    static bool HasCodexManifest(string dir) {
        if (string.IsNullOrEmpty(dir)) return false;
        try {
            string manifest = Path.Combine(dir, "AppxManifest.xml");
            if (!File.Exists(manifest)) return false;
            using (var reader = new StreamReader(manifest, Encoding.UTF8)) {
                char[] buf = new char[4096];
                int read = reader.Read(buf, 0, buf.Length);
                if (read > 0 && ManifestIdentity.IsMatch(new string(buf, 0, read))) return true;
            }
        } catch {
            // Ignore unreadable directories.
        }
        return false;
    }

    static bool IsCodexPath(string fullPath) {
        string name = Path.GetFileName(fullPath).ToLowerInvariant();
        if (name != "codex.exe" && name != "chatgpt.exe") return false;
        long now = System.Diagnostics.Stopwatch.GetTimestamp();
        long expiry;
        if (PathCache.TryGetValue(fullPath, out expiry) && now < Math.Abs(expiry)) return expiry > 0;

        string dir = Path.GetDirectoryName(fullPath);
        if (String.IsNullOrEmpty(dir)) return false;
        string parent = Path.GetDirectoryName(dir);
        // A neighbouring Codex.exe or a generic Programs\Codex folder is not an identity.
        bool match = fullPath.IndexOf(@"\OpenAI.Codex_", StringComparison.OrdinalIgnoreCase) >= 0
            || fullPath.IndexOf(@"\OpenAI\Codex\", StringComparison.OrdinalIgnoreCase) >= 0
            || File.Exists(Path.Combine(dir, "resources", "codex.exe"))
            || File.Exists(Path.Combine(dir, "codex-portable-launcher.txt"))
            || HasCodexManifest(dir)
            || (!String.IsNullOrEmpty(parent) && Path.GetFileName(dir).Equals("app", StringComparison.OrdinalIgnoreCase)
                && (HasCodexManifest(parent) || File.Exists(Path.Combine(parent, "codex-portable-launcher.txt"))));

        if (PathCache.Count >= 256) PathCache.Clear();
        long second = System.Diagnostics.Stopwatch.Frequency;
        PathCache[fullPath] = match ? now + 60 * second : -(now + 5 * second);
        return match;
    }

    static bool IsCodex(uint pid) {
        IntPtr process = OpenProcess(0x1000, false, pid);
        if (process == IntPtr.Zero) return false;
        try {
            int length = 32768;
            var buffer = new StringBuilder(length);
            if (!QueryFullProcessImageName(process, 0, buffer, ref length)) return false;
            string path = buffer.ToString();
            if (!IsCodexPath(path)) return false;
            Images[pid] = path;
            return true;
        } finally {
            CloseHandle(process);
        }
    }

    public static bool Uncovered(IntPtr hwnd, int x, int y, uint owner) {
        IntPtr hit = GetAncestor(WindowFromPoint(new Point { X = x, Y = y }), 2);
        return hit == hwnd || (owner != 0 && ProcessId(hit) == owner);
    }

    static bool IsHostWindow(IntPtr h) {
        if (GetWindow(h, 4) != IntPtr.Zero) return false;
        int cloaked = 0;
        if (DwmGetWindowAttribute(h, 14, out cloaked, 4) == 0 && cloaked != 0) return false;
        if (String.IsNullOrWhiteSpace(Title(h))) return false;
        uint style = unchecked((uint)GetWindowLong(h, -16));
        uint ex = unchecked((uint)GetWindowLong(h, -20));
        if ((style & 0x40000000u) != 0 || (ex & 0x08000080u) != 0) return false;
        bool iconic = IsIconic(h);
        int width = 0, height = 0;
        if (!iconic) {
            Rect r;
            if (!GetWindowRect(h, out r)) return false;
            width = r.Right - r.Left;
            height = r.Bottom - r.Top;
        }
        bool resizableOrTitled = (style & 0x00040000u) != 0
            || ((style & 0x80000000u) == 0 && (style & 0x00C00000u) != 0);
        bool fullscreen = !iconic && width >= 800 && height >= 600 && (ex & 0x00000008u) == 0;
        if (!resizableOrTitled && !fullscreen) return false;
        return iconic || (width >= 360 && height >= 260);
    }

    public static IntPtr[] Windows() {
        var result = new List<IntPtr>();
        // Cache PID -> match only within this enumeration because PIDs can be reused.
        Images.Clear();
        var matches = new Dictionary<uint, bool>();
        var cls = new StringBuilder(256);
        EnumWindows((h, p) => {
            if (!IsWindowVisible(h) || GetClassName(h, cls, cls.Capacity) == 0 || cls.ToString() != "Chrome_WidgetWin_1")
                return true;
            if (!IsHostWindow(h)) return true;
            uint pid = ProcessId(h);
            bool match;
            if (!matches.TryGetValue(pid, out match)) matches[pid] = match = IsCodex(pid);
            if (match) result.Add(h);
            return true;
        }, IntPtr.Zero);
        return result.ToArray();
    }

    public static uint ProcessId(IntPtr h) { uint pid; GetWindowThreadProcessId(h, out pid); return pid; }
    public static string Title(IntPtr h) { var b = new StringBuilder(512); GetWindowText(h, b, 512); return b.ToString(); }
}

// The collector only exchanges frames and sampling modes with its parent.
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
        RegexOptions.IgnoreCase | RegexOptions.Compiled);
    static readonly Regex GenericTitle = new Regex(
        @"^\s*(Codex|ChatGPT)?\s*$",
        RegexOptions.IgnoreCase | RegexOptions.Compiled);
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

    static object[] Composer(UI scope) {
        using (RowCache.Activate()) {
            var anchor = scope.FindAll(TreeScope.Descendants, Permission).Cast<UI>()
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

    // 只在浮窗等待用量时读取对话区直接子项。保留角色锚点和长度，不返回正文。
    static readonly Condition Transcript = new AndCondition(
        new PropertyCondition(UI.ControlTypeProperty, ControlType.Group),
        new OrCondition(new[] { "对话", "對話", "Conversation", "Chat" }.Select(name =>
            (Condition)new PropertyCondition(UI.NameProperty, name)).ToArray()));
    static readonly Regex Speaker = new Regex(@"^(?:ChatGPT|Codex|Assistant)\s*(?:说|說|said|says)?\s*[:：]$",
                                             RegexOptions.IgnoreCase);
    static readonly CacheRequest ReplyCache = ReplyProperties();
    static CacheRequest ReplyProperties() {
        var cache = Properties(true);
        cache.Add(UI.ClassNameProperty);
        return cache;
    }

    static int[] ReplySize(UI root) {
        var group = root.FindFirst(TreeScope.Descendants, Transcript);
        if (group == null || !(group.Current.ClassName ?? "").Contains("thread-scroll-container")) return null;
        int marker = 0, length = 0;
        bool visible = false;
        using (ReplyCache.Activate()) {
            foreach (UI node in group.FindAll(TreeScope.Children, Text)) {
                var el = node.Cached;
                string text = el.Name ?? "";
                if ((el.ClassName ?? "").StartsWith("sr-only")) {
                    if (text == "最新一条回复" || text == "最新一條回覆" || text == "Latest reply") break;
                    marker = Speaker.IsMatch(text) ? ((int[])node.GetCachedPropertyValue(UI.RuntimeIdProperty)).Last() : 0;
                    length = 0;
                    visible = false;
                } else if (marker != 0 && text.Length > 0) {
                    length += text.Length;
                    visible = !el.IsOffscreen;
                }
            }
        }
        return visible && length > 0 ? new[] { marker, length } : null;
    }

    // Only reuse the document for the same live window. Keep reading its current title.
    sealed class DocumentSlot {
        public uint Pid;
        public UI Document;
        public long Until;
    }
    static readonly Dictionary<IntPtr, DocumentSlot> Documents = new Dictionary<IntPtr, DocumentSlot>();
    static UI CurrentDocument(IntPtr hwnd, UI root, System.Windows.Rect rect, out string title) {
        title = "";
        uint pid = MeterWindow.ProcessId(hwnd);
        long now = System.Diagnostics.Stopwatch.GetTimestamp();
        DocumentSlot slot;
        bool reuse = Documents.TryGetValue(hwnd, out slot) && slot.Pid == pid && now < slot.Until;
        Documents.Remove(hwnd);
        for (int i = reuse ? 0 : 1; i <= 1; i++) {
            try {
                var element = i == 0 ? slot.Document : root.FindFirst(TreeScope.Descendants, Document);
                if (element == null) continue;
                var doc = element.Current;
                var b = doc.BoundingRectangle;
                if (doc.IsOffscreen || b.Width < rect.Width*.8 || b.Height < rect.Height*.75) continue;
                title = doc.Name ?? "";
                Documents[hwnd] = i == 0 ? slot : new DocumentSlot {
                    Pid = pid, Document = element, Until = now + System.Diagnostics.Stopwatch.Frequency * 4
                };
                return element;
            } catch (ElementNotAvailableException) {
            } catch (InvalidOperationException) {
            } catch (COMException) {
            }
        }
        return null;
    }

    static object Frame(IntPtr hwnd, IntPtr foreground, uint foregroundPid, uint owner,
                        bool single, bool deep, bool composer, bool progress) {
        var root = UI.FromHandle(hwnd);
        var rect = root.Current.BoundingRectangle;
        bool active = hwnd == foreground || (owner != 0 && owner == foregroundPid);
        if (!active && single) {
            active = MeterWindow.Uncovered(hwnd, (int)(rect.Left + rect.Width / 2),
                (int)(rect.Top + Math.Max(20, rect.Height - 56)), owner);
        }

        string title = "";
        UI docElement = null;
        if (active || single) {
            docElement = CurrentDocument(hwnd,root,rect,out title);
        }

        UI scope = docElement ?? root;
        var names = new List<string>();
        var headers = new List<string>();
        var keys = new List<string>();
        if (active && (deep || GenericTitle.IsMatch(title))) {
            try {
                using (TextCache.Activate()) {
                    var nodes = scope.FindAll(TreeScope.Descendants, Text);
                    int limit = Math.Min(nodes.Count, 2500);
                    double minHeaderX = rect.X + rect.Width * .16;
                    double maxHeaderX = rect.X + rect.Width * .84;
                    double maxHeaderY = rect.Y + 145;
                    for (int i = 0; i < limit; i++) {
                        var cur = nodes[i].Cached;
                        if (cur.IsOffscreen || string.IsNullOrEmpty(cur.Name)) continue;
                        names.Add(cur.Name);
                        var b = cur.BoundingRectangle;
                        if (b.X >= minHeaderX && b.X < maxHeaderX && b.Y < maxHeaderY) {
                            headers.Add(cur.Name);
                            keys.Add(string.Join(".", (int[])nodes[i].GetCachedPropertyValue(UI.RuntimeIdProperty)));
                        }
                    }
                }
            } catch (ElementNotAvailableException) {
            } catch (InvalidOperationException) {
            } catch (COMException) {
            }
        }

        var controls = new object[0];
        if (active && composer) {
            try {
                controls = Composer(scope);
            } catch (ElementNotAvailableException) {
            } catch (InvalidOperationException) {
            } catch (COMException) {
            }
        }
        int[] reply = null;
        if (active && progress) {
            try { reply = ReplySize(scope); }
            catch (ElementNotAvailableException) { }
            catch (InvalidOperationException) { }
            catch (COMException) { }
        }
        string text = string.Join("\n", names);
        if (text.Length > 200000) text = text.Substring(text.Length - 200000);
        var area = Screen.FromHandle(hwnd).WorkingArea;
        return new {
            hwnd = hwnd.ToInt64(), pid = MeterWindow.ProcessId(hwnd), title = MeterWindow.Title(hwnd),
            desktop_image = MeterWindow.Image(MeterWindow.ProcessId(hwnd)),
            document_title = title, reply_size = reply, text, headers, header_keys = keys, composer_controls = controls,
            lightweight = !active, is_codex = true, work = new[] { area.Left, area.Top, area.Right, area.Bottom },
            x = (int)rect.X, y = (int)rect.Y, width = (int)rect.Width, height = (int)rect.Height
        };
    }

    public static int Run(uint owner, int interval, bool adaptive) {
        try { MeterWindow.SetThreadDpiAwarenessContext(new IntPtr(-4)); }
        catch (EntryPointNotFoundException) { }
        Console.OutputEncoding = new UTF8Encoding(false);
        var json = new JavaScriptSerializer();
        bool deep = !adaptive, composer = true, progress = false;
        int idle = 0;
        while (true) {
            var foreground = MeterWindow.GetForegroundWindow();
            uint foregroundPid = MeterWindow.ProcessId(foreground);
            var targets = MeterWindow.Windows();
            var visible = targets.Where(h => !MeterWindow.IsIconic(h)).ToArray();
            foreach (var gone in Documents.Keys.Except(visible).ToArray()) Documents.Remove(gone);
            var frames = new List<object>();
            var failures = new List<string>();
            foreach (IntPtr hwnd in visible) {
                try {
                    frames.Add(Frame(hwnd, foreground, foregroundPid, owner, visible.Length == 1, deep, composer, progress));
                } catch (UnauthorizedAccessException) {
                    failures.Add("access_denied");
                } catch (Exception) {
                    // Never return exception messages, window contents or paths as diagnostics.
                    failures.Add("uia");
                }
            }
            idle = adaptive && visible.Length == 0 ? idle + 1 : 0;
            int delay = idle >= 8 ? 1500 : interval;
            Console.WriteLine(json.Serialize(new {
                at = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(),
                next_ms = delay,
                foreground_hwnd = foreground.ToInt64(),
                foreground_pid = foregroundPid,
                frames,
                targets = targets.Length,
                minimized = targets.Length - visible.Length,
                failures
            }));
            if (adaptive) {
                var mode = Console.ReadLine();
                if (mode == null) return 0;
                deep = mode.Contains("deep");
                progress = mode.Contains("progress");
                composer = mode.Contains("composer");
                // 新客户端在原采集线程中等待，点击收起可提前唤醒。旧客户端仍由此处限频。
                if (mode.StartsWith("now ", StringComparison.Ordinal)) continue;
            }
            Thread.Sleep(delay);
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
