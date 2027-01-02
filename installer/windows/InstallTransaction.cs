// Runs from NSIS's private plug-in directory, never out of either app tree.
// All commands are serialized by setup's mutex. The second mutex also covers
// the interval in which a helper can outlive a terminated setup process.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using FileTime = System.Runtime.InteropServices.ComTypes.FILETIME;

internal static class InstallTransaction
{
    const string Inventory = ".astra-files";
    const string Exe = "AstraHUD.exe";
    const string Launcher = "AstraLauncher.exe";
    const string Run = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const int Recovered = 1, Retained = 2, Pending = 3, Blocked = 4, CleanupPending = 5;
    const int StopFailed = 20, BackupFailed = 21, SwitchFailed = 22, RegisterFailed = 23,
              InvalidPayload = 24, NoSpace = 25, Conflict = 26;
    static string id, version, package, journal, reg;
    static readonly string Plugin = AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
    static readonly StringComparer Paths = StringComparer.OrdinalIgnoreCase;
    static readonly RegistryKey User = RegistryKey.OpenBaseKey(RegistryHive.CurrentUser, RegistryView.Registry32);

    // Use a stable per-user journal outside both trees. The protected snapshot
    // also binds recovery to this product and to the actual directory file IDs.
    sealed class State
    {
        public string Product, Version, PriorVersion, Phase, Old, Target, OriginalId, IncomingId, Files, Token;
        public bool Auto, Restart;
        public Dictionary<string,string> Before, After, Values, Changes, Retire;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct FileInfoNative
    {
        public uint Attributes;
        public FileTime Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateFile(string name, int access, int share,
        IntPtr security, int mode, int flags, IntPtr template);
    [DllImport("kernel32", SetLastError = true)]
    static extern bool GetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle file, out FileInfoNative info);
    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateDirectory(string path, IntPtr security);
    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool MoveFile(string from, string to);
    [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool GetDiskFreeSpaceEx(string path, out ulong free, out ulong total, out ulong unused);

    static void Require(bool condition) { if (!condition) throw new IOException("Unverified setup state"); }
    static string At(string dir, string name) { return Path.Combine(dir, name); }
    static string App(string root) { return At(root, "app"); }
    static string Backup(State s) { return At(s.Old, ".rollback"); }
    static string Stage(State s) { return At(s.Target, ".incoming"); }

    // File.Exists/Directory.Exists hide access errors. Absence must be explicit.
    static FileAttributes? Attributes(string path)
    {
        try { return File.GetAttributes(path); }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }

    static bool Regular(string path, bool directory)
    {
        FileAttributes? a = Attributes(path);
        if (a == null) return false;
        Require((a.Value & FileAttributes.ReparsePoint) == 0 &&
                ((a.Value & FileAttributes.Directory) != 0) == directory);
        return true;
    }

    static void CheckRoot(string path)
    {
        Require(Paths.Equals(path, Path.GetFullPath(path)) && Path.GetDirectoryName(path) != null);
        for (string p = path; p != null; p = Path.GetDirectoryName(p)) Regular(p, true);
    }

    static string Identity(string dir)
    {
        if (!Regular(dir, true)) return null;
        using (var handle = CreateFile(dir, 0, 7, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero))
        {
            FileInfoNative info;
            if (!GetFileInformationByHandle(handle, out info) || (info.Attributes & 1024) != 0)
                throw new IOException("Directory identity unavailable");
            return string.Join("-", info.Volume, info.IndexHigh, info.IndexLow,
                               info.Created.dwHighDateTime, info.Created.dwLowDateTime);
        }
    }

    static void Move(string from, string to, string expected)
    {
        Require(expected != null && Identity(from) == expected && Attributes(to) == null);
        for (int attempt = 0; ; attempt++)
        {
            if (MoveFile(from, to)) break;  // Never replace or copy across volumes.
            int code = Marshal.GetLastWin32Error();
            Trace("move " + Path.GetFileName(from) + " attempt=" + attempt + " error=" + code);
            if (attempt == 20 || (code != 5 && code != 32) || Attributes(to) != null)
                throw new IOException("MoveFileW " + code);
            Thread.Sleep(250);
        }
        Require(Identity(to) == expected);
    }

    static byte[] Protect(string text, string purpose)
    {
        using (var buffer = new MemoryStream())
        {
            using (var gzip = new GZipStream(buffer, CompressionMode.Compress, true))
            using (var writer = new StreamWriter(gzip, Encoding.UTF8)) writer.Write(text);
            return ProtectedData.Protect(buffer.ToArray(), Encoding.UTF8.GetBytes(id + purpose),
                                         DataProtectionScope.CurrentUser);
        }
    }

    static string ReadProtected(string path, string purpose)
    {
        Require(Regular(path, false));
        byte[] data = ProtectedData.Unprotect(File.ReadAllBytes(path), Encoding.UTF8.GetBytes(id + purpose),
                                               DataProtectionScope.CurrentUser);
        using (var gzip = new GZipStream(new MemoryStream(data), CompressionMode.Decompress))
        using (var reader = new StreamReader(gzip)) return reader.ReadToEnd();
    }

    static void WriteNew(string path, byte[] bytes)
    {
        var f = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        try
        {
            using (f)
            {
                f.Write(bytes, 0, bytes.Length);
                f.Flush(true);
            }
        }
        catch { File.Delete(path); throw; }
    }

    static void Publish(string path, byte[] data, bool replace, string previous = null)
    {
        string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        WriteNew(tmp, data);
        try
        {
            if (!replace) { File.Move(tmp, path); return; }
            for (int attempt = 0; ; attempt++)
            {
                try { File.Replace(tmp, path, null); return; }
                catch (IOException ex)
                {
                    // 登记文件偶尔会被短暂占用。只在原内容和待写入内容未变时重试。
                    int code = ex.HResult & 0xffff;
                    if (previous == null || attempt >= 20 || (code != 32 && code != 33 && code != 1175))
                        throw;
                    Trace("replace attempt=" + attempt + " error=" + code);
                    Thread.Sleep(250);
                    Require(ReadFile(path) == previous && ReadFile(tmp) == Convert.ToBase64String(data));
                }
            }
        }
        finally { if (File.Exists(tmp)) File.Delete(tmp); }
    }

    static void Save(State s, string phase)
    {
        bool replace = s.Phase != null;
        s.Phase = phase;
        // Windows 也可能短暂锁定事务日志。只有原日志及临时文件均未改变，才允许重试替换。
        string previous = replace ? ReadFile(journal) : null;
        Publish(journal, Protect(Json.Serialize(s), "/transaction"), replace, previous);
        Trace(phase);
    }

    static State Load()
    {
        State s = Json.Deserialize<State>(ReadProtected(journal, "/transaction"));
        Require(s.Product == id && !string.IsNullOrEmpty(s.IncomingId));
        CheckRoot(s.Target);
        if (s.Old != "") CheckRoot(s.Old);
        return s;
    }

    // Relative paths come only from a build resource or a previous authenticated
    // inventory, never from enumerating a user's files to decide what to delete.
    sealed class Entry
    {
        public string Name, Hash;
        public long Size;
    }

    static IEnumerable<Entry> Entries(string contents)
    {
        using (var input = new StringReader(contents))
        {
            string line;
            while ((line = input.ReadLine()) != null)
            {
                var columns = line.Split('\t');
                Require(columns.Length == 3);
                string name = columns[2];
                Require(!Path.IsPathRooted(name) && name.IndexOfAny(new[]{':','/'}) < 0 &&
                        name.Split('\\').All(p => p != "" && p != "." && p != ".."));
                yield return new Entry { Name = name, Hash = columns[0], Size = long.Parse(columns[1]) };
            }
        }
    }

    static bool Matches(string file, Entry entry)
    {
        if (!Regular(file, false) || new FileInfo(file).Length != entry.Size) return false;
        using (var hash = SHA256.Create())
        using (var stream = File.OpenRead(file))
            return String.Equals(BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", ""),
                                 entry.Hash, StringComparison.OrdinalIgnoreCase);
    }

    static string ReadInventory(string dir, string identity)
    {
        return ReadProtected(At(dir, Inventory), "/files/" + identity);
    }

    static void Verify(string dir, State s)
    {
        Require(Identity(dir) == s.IncomingId && ReadInventory(dir, s.IncomingId) == s.Files);
        var directories = new HashSet<string>(Paths);
        foreach (var e in Entries(s.Files))
        {
            string path = At(dir, e.Name);
            for (string d = Path.GetDirectoryName(path); d != dir && directories.Add(d); d = Path.GetDirectoryName(d))
                Require(Regular(d, true));
            Require(Matches(path, e));
        }
        Require(FileVersionInfo.GetVersionInfo(At(dir, Exe)).FileVersion == s.Version);
    }

    // Only walk known parents. A junction, an extra file or a changed file is
    // never followed or deleted. Remove directories only when actually empty.
    static bool Clean(string dir, string identity, string inventory)
    {
        if (Identity(dir) == null) return true;
        Require(Identity(dir) == identity);
        var directories = new HashSet<string>(Paths);
        foreach (var e in Entries(inventory).OrderBy(e => Paths.Equals(e.Name, Exe)))
        {
            string file = At(dir, e.Name);
            var parents = new Stack<string>();
            for (string d = Path.GetDirectoryName(file); d != dir && !directories.Contains(d); d = Path.GetDirectoryName(d))
                parents.Push(d);
            while (parents.Count > 0)
            {
                string d = parents.Pop();
                if (!Regular(d, true)) break;
                directories.Add(d);
            }
            if (Path.GetDirectoryName(file) != dir && !directories.Contains(Path.GetDirectoryName(file))) continue;
            if (Matches(file, e)) File.Delete(file);
        }
        foreach (string d in directories.OrderByDescending(p => p.Length))
            if (!Directory.EnumerateFileSystemEntries(d).Any()) Directory.Delete(d);
        string marker = At(dir, Inventory);
        if (Regular(marker, false) && ReadInventory(dir, identity) == inventory) File.Delete(marker);
        if (Directory.EnumerateFileSystemEntries(dir).Any()) return false;
        Directory.Delete(dir);
        return true;
    }

    static string Value(string name)
    {
        using (var key = User.OpenSubKey(name == "@Run" ? Run : reg))
        {
            name = name == "@Run" ? id : name;
            object value = key == null ? null : key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
            if (value == null) return null;
            switch (key.GetValueKind(name))
            {
                case RegistryValueKind.String: return "s" + value;
                case RegistryValueKind.ExpandString: return "e" + value;
                case RegistryValueKind.DWord: return "d" + value;
                default: throw new IOException("Unsupported registry value");
            }
        }
    }

    static void SetValue(string name, string value)
    {
        using (var key = User.CreateSubKey(name == "@Run" ? Run : reg))
        {
            string field = name == "@Run" ? id : name;
            if (value == null) key.DeleteValue(field, false);
            else if (value[0] == 'd') key.SetValue(field, int.Parse(value.Substring(1)), RegistryValueKind.DWord);
            else key.SetValue(field, value.Substring(1), value[0] == 'e' ?
                              RegistryValueKind.ExpandString : RegistryValueKind.String);
            key.Flush();
        }
        Require(Value(name) == value);
    }

    static string ReadFile(string file)
    {
        if (!Regular(file, false)) return null;
        Require(new FileInfo(file).Length < 4 * 1024 * 1024);
        return Convert.ToBase64String(File.ReadAllBytes(file));
    }

    static Dictionary<string,string> Registration(string root, string installed)
    {
        return new Dictionary<string,string> {
            {"DisplayName", "s"+id}, {"Publisher", "szhaotingding"}, {"DisplayVersion", "s"+installed},
            {"DisplayIcon", "s"+At(App(root), Exe)}, {"InstallLocation", "s"+root},
            {"UninstallString", "s\"" + At(root, "Uninstall.exe") + "\""},
            {"NoModify", "d1"}, {"NoRepair", "d1"}
        };
    }

    // MSIX 私有视图可能有安装记录，普通桌面进程却读不到。启动回执仅用于定位，
    // 必须由目录身份、当前用户保护的文件清单和逐文件校验共同确认旧安装。
    static int RepairRegistration(string candidate, bool auto, string sources = null)
    {
        string location = Value("InstallLocation");
        if (sources != null) Require(!String.IsNullOrEmpty(location) && location != "s");
        if (location != null && location != "s")
        {
            Require(location.StartsWith("s", StringComparison.Ordinal));
            candidate = location.Substring(1);
        }
        else if (auto)
        {
            string receipt = At(At(Environment.GetEnvironmentVariable("LOCALAPPDATA"), id), "instance.json");
            if (Regular(receipt, false))
            {
                var info = Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(receipt));
                object exe, pid;
                if (info != null && info.TryGetValue("exe", out exe) && exe is string &&
                    info.TryGetValue("pid", out pid) && pid is int && (int)pid > 0 && Running((string)exe, (int)pid))
                {
                    candidate = Path.GetDirectoryName(Path.GetDirectoryName((string)exe));
                    Require(Paths.Equals((string)exe, At(App(candidate), Exe)));
                }
            }
        }
        CheckRoot(candidate);
        string dir = App(candidate), identity = Identity(dir);
        Require(identity != null && Regular(At(candidate, "Uninstall.exe"), false) &&
                Regular(At(candidate, "astra.ini"), false) &&
                File.ReadAllLines(At(candidate, "astra.ini")).Contains("id="+id));
        Require(Regular(At(dir, Exe), false));
        string installed = FileVersionInfo.GetVersionInfo(At(dir, Exe)).FileVersion;
        Require(!String.IsNullOrEmpty(installed));
        if (sources != null)
        {
            // 桌面和 MSIX 的登记可能停在不同版本。先按磁盘版本判断增量是否适用。
            Require(sources.Split(',').Contains(installed));
            if (Value("DisplayVersion") == "s"+installed) return 0;
        }
        string files = ReadInventory(dir, identity);
        Require(Entries(files).Any(e => Paths.Equals(e.Name, Exe)));
        Verify(dir, new State { IncomingId = identity, Files = files, Version = installed });

        // 不覆盖指向其他安装的登记，也不在修复阶段排队抽检。
        var fields = Registration(candidate, installed);
        var before = fields.Keys.ToDictionary(k => k, Value);
        foreach (var pair in fields)
            Require(before[pair.Key] == null || before[pair.Key] == "s" || Paths.Equals(before[pair.Key], pair.Value)
                    || pair.Key == "DisplayVersion" && before[pair.Key].StartsWith("s", StringComparison.Ordinal));
        foreach (var pair in fields)
            if (before[pair.Key] != pair.Value)
            {
                Require(Value(pair.Key) == before[pair.Key]);
                SetValue(pair.Key, pair.Value);
            }
        return 0;
    }

    static void Snapshot(State s)
    {
        // Only these values belong to setup. Preserve other values, including
        // an absent PendingProbe that the previous instance has already consumed.
        s.Changes = Registration(s.Target, s.Version);
        s.Changes.Add("PendingProbe", s.Old == "" ? "sinstall" : "supdate");
        var files = new Dictionary<string,string> {
            {At(s.Target, "astra.ini"), "astra.ini"}, {At(s.Target, "Uninstall.exe"), "Uninstall.exe"},
            {At(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), id + ".lnk"), "Desktop.lnk"},
            {At(Environment.GetFolderPath(Environment.SpecialFolder.Programs,
                         Environment.SpecialFolderOption.Create), id + ".lnk"), "Menu.lnk"}
        };
#if TEST
        files.Add(At(s.Target, "Startup.lnk"), "Startup.lnk");
#else
        files.Add(At(Environment.GetFolderPath(Environment.SpecialFolder.Startup,
                            Environment.SpecialFolderOption.Create), id + ".lnk"), "Startup.lnk");
        s.Changes.Add("@Run", null);
#endif
        Require(files.Keys.All(Path.IsPathRooted));
        s.Values = s.Changes.Keys.ToDictionary(k => k, Value);
        s.Before = files.Keys.ToDictionary(k => k, ReadFile);
        s.After = files.ToDictionary(k => k.Key, k => ReadFile(At(Plugin, k.Value)));
        Require(s.After.Values.All(v => !string.IsNullOrEmpty(v)));
        if (!Paths.Equals(s.Old, s.Target))
            foreach (var f in files.Keys.Where(f => Paths.Equals(Path.GetDirectoryName(f), s.Target)))
                Require(s.Before[f] == null);
        if (s.Old == "") Require(s.Before.Values.All(v => v == null));
        if (s.Old != "" && !Paths.Equals(s.Old, s.Target))
        {
            string[] names = { "astra.ini", "Uninstall.exe",
#if TEST
                "Startup.lnk"
#endif
            };
            s.Retire = names.Select(n => At(s.Old, n)).ToDictionary(n => n, ReadFile);
        }
    }

    // Idempotent in either direction. Never overwrite a third, unrelated value
    // if the user changed it after an interruption.
    static void Register(State s, bool forward)
    {
        foreach (var item in s.After)
        {
            string path = item.Key, was = s.Before[path], now = ReadFile(path);
            string wanted = forward ? item.Value : was;
            if (now == wanted) continue;
            Require(now == (forward ? was : item.Value));
            if (wanted == null) File.Delete(path);
            else Publish(path, Convert.FromBase64String(wanted), now != null, now);
            Require(ReadFile(path) == wanted);
        }
        foreach (var item in s.Changes)
        {
            string name = item.Key, was = s.Values[name], now = Value(name);
            string wanted = forward ? item.Value : was;
            if (now == wanted) continue;
            // The new HUD can consume its pending probe before the commit is durable.
            bool consumed = !forward && name == "PendingProbe" && s.Phase == "launching" && now == null;
            Require(consumed || now == (forward ? was : item.Value));
            SetValue(name, wanted);
        }
        if (!forward && s.Old == "")
        {
            using (var key = User.OpenSubKey(reg))
                if (key == null || key.ValueCount != 0 || key.SubKeyCount != 0) return;
            User.DeleteSubKey(reg, false);
        }
    }

    static bool Running(string exe, int pid = 0)
    {
        foreach (Process p in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(exe)))
        using (p)
        {
            try { if ((pid == 0 || p.Id == pid) && Paths.Equals(p.MainModule.FileName, exe)) return true; }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { } // Other users' processes may be inaccessible.
        }
        return false;
    }

    static bool RunningApp(string dir)
    {
        return Running(At(dir, Exe)) || Running(At(dir, Launcher));
    }

    static void WaitForExit(string dir)
    {
        for (int count = 0; count < 20 && RunningApp(dir); count++) Thread.Sleep(100);
        Require(!RunningApp(dir));
    }

    static void Stop(string root)
    {
        string exe = At(App(root), Exe);
        Require(Regular(exe, false));
        using (var p = Process.Start(new ProcessStartInfo(exe, "--shutdown") { UseShellExecute = false }))
            Require(p.WaitForExit(15000) && p.ExitCode == 0);
        WaitForExit(App(root));
    }

    static void Start(string root, string expectedVersion = null)
    {
        string exe = At(App(root), Exe);
        Require(Regular(exe, false));
        // 回滚可能跨越启动器版本。只运行当前目录受保护清单中登记的原生入口。
        string dir = App(root), startup = exe;
        if (Regular(At(dir, Inventory), false))
        {
            var launcher = Entries(ReadInventory(dir, Identity(dir))).SingleOrDefault(e => Paths.Equals(e.Name, Launcher));
            if (launcher != null)
            {
                startup = At(dir, Launcher);
                Require(Matches(startup, launcher));
            }
        }
        using (var process = Process.Start(new ProcessStartInfo(startup, "--startup") {
            WorkingDirectory = App(root), UseShellExecute = false }))
        {
            Require(process != null);
            if (expectedVersion == null) return;
            // --startup is a supervisor. Only the actual background HUD writes
            // this receipt, after Qt, settings and the single-instance lock are ready.
            string receipt = At(At(Environment.GetEnvironmentVariable("LOCALAPPDATA"), id), "instance.json");
            for (int n = 0; n < 150 && !process.HasExited; n++)
            {
                Thread.Sleep(100);
                try
                {
                    var info = Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(receipt));
                    if (info != null && info.ContainsKey("version") && info.ContainsKey("exe") && info.ContainsKey("pid") &&
                        (string)info["version"] == expectedVersion && Paths.Equals((string)info["exe"], exe) &&
                        Running(exe, (int)info["pid"])) return;
                }
                catch (IOException) { }
                catch (ArgumentException) { }
            }
            throw new IOException("No startup receipt for the new HUD");
        }
    }

    static int Begin(string old, string dest, bool auto)
    {
        Require(Attributes(journal) == null && Value("InstallLocation") == (old == "" ? null : "s"+old));
        CheckRoot(dest);
        var s = new State { Product = id, Version = version, Old = old, Target = dest, Auto = auto,
                            Files = package, Token = Guid.NewGuid().ToString("N") };
        if (old != "")
        {
            CheckRoot(old);
            s.OriginalId = Identity(App(old));
            s.PriorVersion = Value("DisplayVersion");
            Require(s.OriginalId != null && Regular(At(App(old), Exe), false) &&
                    Regular(At(old, "Uninstall.exe"), false) && Regular(At(old, "astra.ini"), false));
            Require(Attributes(Backup(s)) == null);
        }
        Directory.CreateDirectory(dest);
        if (!Paths.Equals(dest, old)) Require(!Directory.EnumerateFileSystemEntries(dest).Any());
        ulong available, total, unused;
        if (!GetDiskFreeSpaceEx(dest, out available, out total, out unused) ||
            available < (ulong)Entries(package).Sum(e => e.Size + 4096) + 4194304) return NoSpace;
        Require(CreateDirectory(Stage(s), IntPtr.Zero));
        s.IncomingId = Identity(Stage(s));
        try { Save(s, "staging"); }
        catch
        {
            if (s.IncomingId != null && Identity(Stage(s)) == s.IncomingId) Directory.Delete(Stage(s));
            throw;
        }
        WriteNew(At(Stage(s), Inventory), Protect(package, "/files/" + s.IncomingId));
        return 0;
    }

    // 增量包只补齐新清单内未随包提供的普通文件。逐层拒绝重解析点，
    // 复制前核对旧内容，复制后仍对整个暂存目录执行与完整包相同的验证。
    static void ReuseInstalled(State s, string from)
    {
        Require(s.Old != "" && Paths.Equals(s.Old, s.Target) &&
                from.Split(',').Any(v => v.Length > 0 && s.PriorVersion == "s"+v));
        string old = App(s.Old), stage = Stage(s);
        Require(Identity(old) == s.OriginalId && Identity(stage) == s.IncomingId);
        var prior = Entries(ReadInventory(old, s.OriginalId)).ToDictionary(e => e.Name, Paths);
        var checkedDirs = new HashSet<string>(Paths);
        foreach (var e in Entries(s.Files))
        {
            string dest = At(stage, e.Name);
            string parent = Path.GetDirectoryName(e.Name);
            if (parent.Length != 0 && checkedDirs.Add(parent))
            {
                CheckRoot(At(stage, parent));
                Directory.CreateDirectory(At(stage, parent));
            }
            if (Regular(dest, false)) continue;
            Entry before;
            Require(prior.TryGetValue(e.Name, out before) && before.Hash == e.Hash && before.Size == e.Size);
            string source = At(old, e.Name);
            string sourceDir = Path.GetDirectoryName(source);
            if (checkedDirs.Add(sourceDir)) CheckRoot(sourceDir);
            Require(Matches(source, e));
            File.Copy(source, dest, false);
        }
    }

    static int Activate(State s, string from)
    {
        Require(s.Phase == "staging" && s.Version == version && s.Files == package);
        if (from != null) ReuseInstalled(s, from);
        Verify(Stage(s), s);
        if (s.Old != "")
        {
            Require(Identity(App(s.Old)) == s.OriginalId && Value("InstallLocation") == "s"+s.Old);
            s.Restart = s.Auto && RunningApp(App(s.Old));
            Save(s, "stopping");
            try { Checkpoint("stop"); Stop(s.Old); }
            catch (Exception ex) { Trace(ex.Message); return StopFailed; }
            if (Paths.Equals(s.Old, s.Target))
            {
                Save(s, "backup");
                try
                {
                    Move(App(s.Old), Backup(s), s.OriginalId);
                    Require(Regular(At(Backup(s), Exe), false));
                }
                catch (Exception ex) { Trace(ex.Message); return BackupFailed; }
            }
        }
        Save(s, "activating");
        try { Move(Stage(s), App(s.Target), s.IncomingId); }
        catch (Exception ex) { Trace(ex.Message); return SwitchFailed; }
        Verify(App(s.Target), s);
        return 0;
    }

    static int Commit(State s)
    {
        Require(s.Phase == "activating" && Identity(App(s.Target)) == s.IncomingId &&
                Value("InstallLocation") == (s.Old == "" ? null : "s"+s.Old));
        Snapshot(s);
        Save(s, "registering");
        Register(s, true);
        Checkpoint("registered");
        if (s.Auto)
        {
            Save(s, "launching");
            Start(s.Target, s.Version);
            Checkpoint("launched");
        }
        // The only commit point. Cleanup must never roll a completed install back.
        Save(s, "committed");
        return Retire(s);
    }

    static int Retire(State s)
    {
        try
        {
            bool retained = false;
            if (s.Old != "")
            {
                // Migration leaves the source in place until the registration
                // commits. Neither move ever crosses the volume boundary.
                if (s.Retire != null && Identity(App(s.Old)) == s.OriginalId)
                    Move(App(s.Old), Backup(s), s.OriginalId);
                string old = Backup(s);
                if (Identity(old) != null)
                {
                    Require(Identity(old) == s.OriginalId);
                    string inventory = null;
                    if (Regular(At(old, Inventory), false))
                    {
                        try { inventory = ReadInventory(old, s.OriginalId); }
                        catch (CryptographicException) { } // A foreign marker is not an inventory.
                    }
                    // Older releases have no trusted list. Keep the tree rather
                    // than applying the new release's deletion list to it.
                    if (inventory == null && !Directory.EnumerateFileSystemEntries(old).Any())
                        Directory.Delete(old);
                    else if (inventory == null || !Clean(old, s.OriginalId, inventory))
                    {
                        Move(old, At(s.Old, ".astra-preserved-" + s.Token), s.OriginalId);
                        retained = true;
                    }
                }
                if (s.Retire != null)
                {
                    foreach (var item in s.Retire)
                    {
                        string actual = ReadFile(item.Key);
                        if (actual == null) continue;
                        if (actual == item.Value) File.Delete(item.Key);
                        else retained = true;
                    }
                    if (Directory.Exists(s.Old) && !Directory.EnumerateFileSystemEntries(s.Old).Any())
                        Directory.Delete(s.Old);
                }
            }
            File.Delete(journal);
            return retained ? Retained : 0;
        }
        catch (Exception ex)
        {
            Trace("cleanup deferred " + ex.Message);
            return Pending;
        }
    }

    static int Recover()
    {
        if (Attributes(journal) == null) return 0;
        State s = Load();
        Trace("recover " + s.Phase);
        if (s.Phase == "committed")
        {
            Require(Value("InstallLocation") == "s"+s.Target && Value("DisplayVersion") == "s"+s.Version &&
                    Regular(At(s.Target, "Uninstall.exe"), false) && Regular(At(s.Target, "astra.ini"), false));
            Verify(App(s.Target), s);
            int result = Retire(s);
            return result == Pending ? CleanupPending : result == 0 ? Recovered : result;
        }

        if (s.Phase != "restored")
        {
            string active = App(s.Target);
            if (Identity(active) == s.IncomingId)
            {
                if (RunningApp(active)) Stop(s.Target);
                Move(active, Stage(s), s.IncomingId);
            }
            if (s.Old != "")
            {
                if (Paths.Equals(s.Target, s.Old) && Identity(App(s.Old)) == null)
                    Move(Backup(s), App(s.Old), s.OriginalId);
                Require(Identity(App(s.Old)) == s.OriginalId && Regular(At(App(s.Old), Exe), false));
            }
            if (s.Phase == "registering" || s.Phase == "launching") Register(s, false);
            if (s.Old != "")
            {
                Require(Value("InstallLocation") == "s"+s.Old && Value("DisplayVersion") == s.PriorVersion &&
                        Regular(At(s.Old, "Uninstall.exe"), false) && Regular(At(s.Old, "astra.ini"), false));
                if (s.Restart && !RunningApp(App(s.Old))) Start(s.Old);
            }
            Save(s, "restored");
        }
        try
        {
            if (!Clean(Stage(s), s.IncomingId, s.Files))
                Move(Stage(s), At(s.Target, ".astra-preserved-" + s.Token), s.IncomingId);
            File.Delete(journal);
            return Recovered;
        }
        catch (Exception ex)
        {
            // The failed stage itself can still be locked. The old install is
            // already usable. Retry only this cleanup on the next invocation.
            Trace("stage retained " + ex.Message);
            return Pending;
        }
    }

    static int Uninstall(string root)
    {
        CheckRoot(root);
        Require(Value("InstallLocation") == "s"+root && Attributes(journal) == null);
        string dir = App(root), identity = Identity(dir);
        string inventory = ReadInventory(dir, identity);
        Require(inventory == package);
        WaitForExit(dir);
        return Clean(dir, identity, inventory) ? 0 : Retained;
    }

    static void Trace(string text)
    {
#if TEST
        string log = Environment.GetEnvironmentVariable("ASTRA_SETUP_TRACE");
        if (!string.IsNullOrEmpty(log))
            try { File.AppendAllText(log, DateTime.UtcNow.ToString("O")+" "+text+"\r\n"); }
            catch (IOException) { }
#endif
    }

    static void Checkpoint(string name)
    {
#if TEST
        string fault = Environment.GetEnvironmentVariable("ASTRA_SETUP_FAULT");
        if (fault == "pause-" + name)
        {
            Trace("paused " + name);
            Thread.Sleep(30000);
        }
        if (fault == name || fault == "pause-" + name) throw new IOException("TEST: " + name);
#endif
    }

    static int Main(string[] args)
    {
        int error = Blocked;
        try
        {
            using (var input = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("files.tsv")))
            {
                id = input.ReadLine();
                version = input.ReadLine();
                package = input.ReadToEnd();
            }
            reg = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + id;
            journal = At(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), id + ".setup-state");
            using (var mutex = new Mutex(false, @"Local\" + id + "-SetupWorker"))
            {
                try { if (!mutex.WaitOne(10000)) return Blocked; }
                catch (AbandonedMutexException) { }
                try
                {
                    switch (args[0])
                    {
                        case "recover": return Recover();
                        case "repair": return RepairRegistration(args[1], args[2] == "1");
                        case "check-delta": return RepairRegistration(null, false, args[1]);
                        case "begin": error = Conflict; return Begin(args[1], args[2], args[3] == "1");
                        case "activate": error = InvalidPayload; return Activate(Load(), args.Length > 1 ? args[1] : null);
                        case "commit": error = RegisterFailed; return Commit(Load());
                        case "uninstall": return Uninstall(args[1]);
                        default: return Blocked;
                    }
                }
                finally { mutex.ReleaseMutex(); }
            }
        }
        catch (Exception ex)
        {
            Trace(ex.ToString());
            return error;
        }
    }
}
