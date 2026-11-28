using System.Diagnostics;
using System.Drawing;
using System.Text;
using System.Text.Json;
using Microsoft.Win32;

namespace StatusSender;

internal static class Program
{
    public const string AppVersion = "v4.0.4";

    public static AppConfig Cfg = new();
    public static readonly Sensor Sensor = new();
    public static HttpService? Http;
    public static FormMain? Form;
    public static volatile Snapshot? Latest;

    /// <summary>手动锁定文案（空 = 未锁定）。只作为**事实**上报，怎么用交给插件端。</summary>
    public static string ManualLockStatus = "";

    // ================================================================
    //  自愈（v4.0.2）
    //
    //  事故复盘（2026-10-13）：12:24:08 那次采集永久卡住 →
    //    · HTTP 仍 200、online=true，看起来"在线"
    //    · Latest 快照冻结、cursor 停在 19、不再产生任何事件
    //    · AstrBot 插件端（10 秒一拉）永远拿到同一份数据 → 连续 5 小时静默不注入
    //  旧版没有任何超时，一次卡死就是永久卡死。这里用看门狗兜底：
    //    ① 超过 stall_soft_sec 没有成功采集 → 重建采集循环（丢弃卡死的那一代）
    //    ② 连续重建 stall_restart_after 次仍没恢复 → 放开端口、拉起自身新实例后退出
    //  另外把"数据有多旧"暴露到 /status（collect_age_sec / collect_stalled），
    //  让插件端/页面能一眼看出"在线但数据是死的"。
    // ================================================================

    private static CancellationTokenSource? _collectCts;
    private static int _collectGeneration;        // 采集循环代号：老循环不得覆盖新循环的数据
    private static long _lastPublishTicks;        // 最近一次成功采集并发布的时刻
    private static long _softRecoveries;          // 连续软恢复次数（成功采集即清零）
    private static long _totalRecoveries;         // 累计软恢复次数
    private static long _processRestarts;         // 累计"决定重启进程"次数
    private static bool _consoleMode;             // 命令行模式：不弹窗、不真重启自身

    /// <summary>演练（--stalltest）用：让接下来 N 代采集循环假装卡死</summary>
    internal static int SimulateStallCount;

    /// <summary>演练（--stalltest）用：即使是命令行模式也允许走"重启自身"这条路径</summary>
    internal static bool AllowRestartInConsole;

    /// <summary>距最近一次成功采集过了多少秒（-1 = 还没采过）</summary>
    public static double LastCollectAgeSec
    {
        get
        {
            long t = Interlocked.Read(ref _lastPublishTicks);
            return t == 0 ? -1 : (DateTime.UtcNow.Ticks - t) / (double)TimeSpan.TicksPerSecond;
        }
    }

    /// <summary>数据是否已经陈旧到算"卡死"</summary>
    public static bool CollectStalled
    {
        get
        {
            double age = LastCollectAgeSec;
            return age >= 0 && age >= Math.Max(10, Cfg.stall_soft_sec);
        }
    }

    public static long TotalRecoveries => Interlocked.Read(ref _totalRecoveries);
    public static long ProcessRestarts => Interlocked.Read(ref _processRestarts);

    private static readonly JsonSerializerOptions DumpOpts = new()
    {
        WriteIndented = true,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    [STAThread]
    private static void Main(string[] args)
    {
        var configPath = AppConfig.ResolvePath();
        // 命令行模式 = 下面那几个显式的诊断入口。**注意 `--startup` 不算**：
        // 它是注册表自启拉起的正常 GUI 进程，看门狗的"重启自身"必须对它有效。
        _consoleMode = args.Length > 0
                       && args[0] is "--selftest" or "--serve" or "--stalltest" or "--uitest" or "--autostart";

        // ---- 先读配置（无界面模式也不写盘）----
        if (File.Exists(configPath))
        {
            try { Cfg = JsonSerializer.Deserialize<AppConfig>(File.ReadAllText(configPath)) ?? new AppConfig(); }
            catch { Cfg = new AppConfig(); }
        }

        // ---- 无界面模式（供调试/自检；正式使用不带参数）----
        if (args.Length > 0)
        {
            switch (args[0])
            {
                case "--selftest":
                    RunSelfTest(args.Length > 1 ? args[1] : "selftest.json").GetAwaiter().GetResult();
                    return;
                case "--serve":
                    RunHeadlessServe(args.Length > 1 ? int.Parse(args[1]) : Cfg.server_port).GetAwaiter().GetResult();
                    return;
                case "--stalltest":
                    RunStallTest(
                        args.Length > 1 ? int.Parse(args[1]) : 5099,
                        args.Length > 2 ? int.Parse(args[2]) : 1,
                        args.Length > 3 ? int.Parse(args[3]) : 99).GetAwaiter().GetResult();
                    return;
                case "--uitest":
                    RunUiTest();
                    return;
                case "--autostart":
                    RunAutoStartCli(args.Length > 1 ? args[1] : "status");
                    return;
            }
        }

        // ---- 正常启动：首次运行落盘默认配置 ----
        if (!File.Exists(configPath))
        {
            Cfg = AppConfig.CreateDefault();
            File.WriteAllText(configPath, JsonSerializer.Serialize(Cfg, DumpOpts));
        }

        // 由开机自启拉起时（注册表 Run 项带 --startup）：直接进托盘，不弹窗
        if (args.Contains("--startup"))
        {
            Cfg.start_minimized = true;
        }

        Sensor.StartDisplayMonitor();
        StartHttp();
        StartCollector();
        StartWatchdog();

        ApplicationConfiguration.Initialize();
        Form = new FormMain();
        Application.Run(Form);
    }

    /// <summary>只构造窗口、不显示，用来验证 UI 代码不会一启动就崩。同时把两张窗口截图写到 exe 目录。</summary>
    private static void RunUiTest()
    {
        ApplicationConfiguration.Initialize();
        using (var f = new FormMain())
        {
            f.CreateControl();
            Shot(f, "uitest_main.png");
        }
        using (var s = new SettingsForm())
        {
            s.CreateControl();
            Shot(s, "uitest_settings.png");
        }
        File.WriteAllText(Path.Combine(AppContext.BaseDirectory, "uitest.ok"),
            $"UI 构造正常 {DateTime.Now:HH:mm:ss}  cfg.port={Cfg.server_port} cfg.interval={Cfg.check_interval} cfg.mediaPoll={Cfg.media_poll_sec}");
        Console.WriteLine("UI 构造正常（uitest_main.png / uitest_settings.png 已写出）");
    }

    /// <summary>把窗口渲染成 PNG（先挪到屏幕外显示再截，避免闪屏；失败只记日志）。</summary>
    private static void Shot(Form f, string file)
    {
        try
        {
            f.StartPosition = FormStartPosition.Manual;
            f.Location = new Point(-4000, -4000);
            f.Show();
            Application.DoEvents();
            Thread.Sleep(250);
            Application.DoEvents();
            using var bmp = new Bitmap(f.Width, f.Height);
            f.DrawToBitmap(bmp, new Rectangle(0, 0, f.Width, f.Height));
            bmp.Save(Path.Combine(AppContext.BaseDirectory, file),
                System.Drawing.Imaging.ImageFormat.Png);
            f.Hide();
        }
        catch (Exception ex) { Log($"UI 截图失败({file}): {ex.Message}"); }
    }

    // ---------------------------------------------------------------- 采集循环
    public static void StartCollector()
    {
        _collectCts?.Cancel();
        var cts = new CancellationTokenSource();
        _collectCts = cts;

        int gen = Interlocked.Increment(ref _collectGeneration);
        // 给新一代一个宽限期：看门狗按"最后一次成功采集"判定，重建后不会连环触发
        Interlocked.Exchange(ref _lastPublishTicks, DateTime.UtcNow.Ticks);

        _ = Task.Run(async () =>
        {
            while (!cts.IsCancellationRequested)
            {
                try
                {
                    if (SimulateStallCount > 0)
                    {
                        SimulateStallCount--;
                        Log("🧪 演练：模拟一次采集卡死（这一轮永不返回）");
                        await Task.Delay(Timeout.Infinite, CancellationToken.None);
                    }

                    var snap = await Sensor.CollectAsync();

                    // 已经被新一代采集循环接管 → 老循环直接退出，绝不发布过期数据
                    // （卡死的那一代如果哪天"复活"，也不会把旧快照盖回 Latest）
                    if (gen != Volatile.Read(ref _collectGeneration)) return;

                    Latest = snap;
                    Interlocked.Exchange(ref _lastPublishTicks, DateTime.UtcNow.Ticks);
                    Interlocked.Exchange(ref _softRecoveries, 0);
                    Form?.UpdateFromSnapshot(snap);
                }
                catch (Exception ex)
                {
                    // 旧版这里是 catch { }：出错就静默重试。现在记一行，方便事后复盘
                    Log($"⚠️ 采集异常（忽略，下一轮重试）: {ex.GetType().Name}: {ex.Message}");
                }

                try { await Task.Delay(TimeSpan.FromSeconds(Math.Max(1, Cfg.check_interval)), cts.Token); }
                catch { break; }
            }
        }, cts.Token);
    }

    // ---------------------------------------------------------------- 看门狗（自愈）
    public static void StartWatchdog()
    {
        var t = new Thread(WatchdogLoop) { IsBackground = true, Name = "collect-watchdog" };
        t.Start();
        Log($"🛡️ 看门狗启动：{Math.Max(10, Cfg.stall_soft_sec)}s 无成功采集 → 重建采集循环；"
            + $"连续 {Math.Max(1, Cfg.stall_restart_after)} 次 → 重启自身进程");
    }

    private static void WatchdogLoop()
    {
        while (true)
        {
            Thread.Sleep(2000);
            try { CheckWatchdog(); }
            catch (Exception ex) { Log("看门狗异常: " + ex.Message); }
        }
    }

    private static void CheckWatchdog()
    {
        if (!Cfg.watchdog_enable) return;

        double age = LastCollectAgeSec;
        if (age < 0) return;                                   // 还没采到第一份，不算卡死
        int soft = Math.Max(10, Cfg.stall_soft_sec);
        if (age < soft) return;

        long n = Interlocked.Increment(ref _softRecoveries);
        Interlocked.Increment(ref _totalRecoveries);
        Log($"⚠️ 采集卡死 {age:F0}s（阈值 {soft}s）→ 重建采集循环（连续第 {n} 次，累计 {TotalRecoveries} 次）");
        Form?.Notify("采集卡死，正在自愈", $"已 {age:F0} 秒没有成功采集，正在重建采集循环（第 {n} 次）");

        StartCollector();                                      // 软恢复：丢掉卡死的那一代，起新的一代

        if (n >= Math.Max(1, Cfg.stall_restart_after)) RestartProcess();
    }

    /// <summary>软恢复反复无效时的最后手段：放开端口 → 拉起自身新实例 → 本进程退出。</summary>
    private static void RestartProcess()
    {
        Interlocked.Increment(ref _processRestarts);

        if (_consoleMode && !AllowRestartInConsole)
        {
            Log("🧪 命令行模式：跳过真正的进程重启，只保留软恢复");
            Interlocked.Exchange(ref _softRecoveries, 0);
            return;
        }

        try
        {
            Http?.Dispose();                 // 先放开 5000，新实例才好绑（TIME_WAIT 由 HttpService 重试兜底）
            Thread.Sleep(400);

            string? exe = Environment.ProcessPath;
            if (string.IsNullOrEmpty(exe)) { Log("⚠️ 取不到自身路径，放弃重启（继续软恢复）"); return; }

            var p = Process.Start(new ProcessStartInfo(exe, "--startup")
            {
                UseShellExecute = true,
                WorkingDirectory = AppContext.BaseDirectory,
            });
            if (p == null) { Log("⚠️ 新实例没起来，放弃重启（继续软恢复）"); return; }

            Form?.Notify("采集反复卡死，已重启自身", $"新实例已拉起（pid={p.Id}），本进程即将退出");
            Log($"↻ 已拉起新实例 pid={p.Id}，本进程退出");
            Thread.Sleep(400);
            Form?.HideTray();                // 收掉托盘图标，避免留下幽灵图标
            Thread.Sleep(400);
            Environment.Exit(0);
        }
        catch (Exception ex)
        {
            Log("⚠️ 重启进程失败（继续软恢复）: " + ex.Message);
        }
    }

    // ---------------------------------------------------------------- 日志
    private static readonly object _logLock = new();
    private static string LogPath => Path.Combine(AppContext.BaseDirectory, "status_sender.log");

    /// <summary>滚动写 status_sender.log（同 exe 目录，>512KB 轮转一份 .1）。写失败一律忽略。</summary>
    public static void Log(string msg)
    {
        try
        {
            lock (_logLock)
            {
                var fi = new FileInfo(LogPath);
                if (fi.Exists && fi.Length > 512 * 1024)
                {
                    try { File.Delete(LogPath + ".1"); } catch { }
                    try { File.Move(LogPath, LogPath + ".1"); } catch { }
                }
                File.AppendAllText(LogPath,
                    $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] {msg}{Environment.NewLine}", Encoding.UTF8);
            }
        }
        catch { }
    }

    public static bool StartHttp()
    {
        Http?.Dispose();
        Http = new HttpService(Sensor, () => Latest, () => Cfg);
        if (Http.Start(Cfg.server_port, out string err)) return true;
        MessageBox.Show($"无法监听端口 {Cfg.server_port}：{err}\n\n请在设置里换一个端口。", "端口错误");
        return false;
    }

    public static void ReloadConfig()
    {
        var path = ResolveConfigPath();
        if (!File.Exists(path)) return;
        try { Cfg = JsonSerializer.Deserialize<AppConfig>(File.ReadAllText(path)) ?? Cfg; } catch { }

        if (Http == null || Http.Port != Cfg.server_port) StartHttp();
        SetAutoStart(Cfg.auto_start);
        StartCollector();
        Form?.UpdateServerInfo();
    }

    public static string ResolveConfigPath()
    {
        var p = Path.Combine(AppContext.BaseDirectory, "config.json");
        if (File.Exists(p)) return p;
        return Path.Combine(Directory.GetCurrentDirectory(), "config.json");
    }

    // ---------------------------------------------------------------- 无界面模式

    /// <summary>
    /// 命令行管理开机自启（方便部署后核对，不用开 GUI）：
    ///   StatusSender.exe --autostart status   查看当前注册了什么
    ///   StatusSender.exe --autostart on       写入注册表 Run 项
    ///   StatusSender.exe --autostart off      删除
    /// </summary>
    private static void RunAutoStartCli(string action)
    {
        switch (action)
        {
            case "on":
            {
                bool ok = SetAutoStart(true, out string msg);
                Console.WriteLine($"写入注册表: {(ok ? "成功" : "失败")}");
                Console.WriteLine($"  值 = {GetAutoStartRaw()}");
                if (!string.IsNullOrEmpty(msg)) Console.WriteLine($"  {msg}");
                break;
            }
            case "off":
                SetAutoStart(false, out _);
                Console.WriteLine($"已关闭。当前值 = '{GetAutoStartRaw()}'");
                break;
            default:
                Console.WriteLine($"exe           = {ExePath}");
                Console.WriteLine($"注册表 Run 值 = '{GetAutoStartRaw()}'");
                Console.WriteLine($"旧版计划任务  = {(HasLegacyTask() ? $"仍在（需管理员执行：schtasks /delete /tn \"{LegacyTaskName}\" /f）" : "不存在")}");
                break;
        }
    }

    private static async Task RunSelfTest(string outFile)
    {
        Sensor.StartDisplayMonitor();
        await Task.Delay(600);
        var snap = await Sensor.CollectAsync();
        Interlocked.Exchange(ref _lastPublishTicks, DateTime.UtcNow.Ticks);   // 让 collect_age_sec 有意义
        var payload = new
        {
            app_version = AppVersion,
            snapshot = snap,
            cursor = Sensor.Cursor,
            events = Sensor.EventsSince(0),
            legacy_status = HttpService.BuildLegacyStatus(snap),
        };
        File.WriteAllText(outFile, JsonSerializer.Serialize(payload, DumpOpts), Encoding.UTF8);
        Console.WriteLine($"selftest 写入 {outFile}");
    }

    private static async Task RunHeadlessServe(int port)
    {
        Sensor.StartDisplayMonitor();
        StartCollector();
        StartWatchdog();
        var http = new HttpService(Sensor, () => Latest, () => new AppConfig { server_port = port, compat_legacy_status = true });
        if (!http.Start(port, out string err)) { Console.WriteLine($"监听失败: {err}"); return; }
        Console.WriteLine($"headless HTTP 已启动: http://<本机IP>:{port}/status");
        while (true) await Task.Delay(1000);
    }

    /// <summary>
    /// 自愈演练：故意让接下来 N 代采集循环卡死，验证看门狗的两级自愈。
    ///   StatusSender.exe --stalltest [port] [stalls] [restart_after]
    ///   默认   --stalltest 5099 1 99     （只演练软恢复，不真重启）
    ///   全量   --stalltest 5095 3 2      （软恢复 2 次 → 真重启自身进程）
    /// 预期：/status 的 ts 重新开始前进、collector_recoveries 增长、collect_stalled 回到 false。
    /// </summary>
    private static async Task RunStallTest(int port, int stalls, int restartAfter)
    {
        Cfg.server_port = port;
        Cfg.check_interval = 2;
        Cfg.stall_soft_sec = 6;               // 测试用短阈值，演练只需要十几秒
        Cfg.stall_restart_after = Math.Max(1, restartAfter);
        SimulateStallCount = Math.Max(1, stalls);
        AllowRestartInConsole = true;         // 演练就是要走"重启自身"那条路

        Sensor.StartDisplayMonitor();
        StartCollector();
        StartWatchdog();

        var http = new HttpService(Sensor, () => Latest, () => Cfg);
        if (!http.Start(port, out string err)) { Console.WriteLine($"监听失败: {err}"); return; }
        Console.WriteLine($"🧪 自愈演练：port={port} stalls={stalls} restart_after={Cfg.stall_restart_after}"
                          + $"  http://127.0.0.1:{port}/status");
        while (true) await Task.Delay(1000);
    }

    // ---------------------------------------------------------------- 开机自启
    //
    // v4 换成**注册表 HKCU\...\Run**，不再用计划任务：
    //   · 不需要管理员（计划任务那条路被 v3.0.1 的 /rl HIGHEST 任务卡住：
    //     普通权限去 /create /f 覆盖会被拒绝，而旧代码 catch{} 静默吞掉了）
    //   · 没有"任务计划里到底注册了什么"这种看不见的状态
    //   · 登录后在用户会话里启动，托盘图标正常出现
    // 同时会尽力清理 v3.0.1 留下的同名计划任务（删不掉会明确提示需要管理员）。
    private const string RunKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string AutoStartValueName = "AstrBotStatusSender";
    private const string LegacyTaskName = "AstrBotStatusSender";
    public static string LegacyTaskNamePublic => LegacyTaskName;

    private static string ExePath =>
        Environment.ProcessPath ?? Path.Combine(AppContext.BaseDirectory, "StatusSender.exe");

    /// <summary>自启命令行：带 --startup，启动时直接进托盘不弹窗。</summary>
    public static string AutoStartCommand() => $"\"{ExePath}\" --startup";

    public static string GetAutoStartRaw()
    {
        try
        {
            using var k = Registry.CurrentUser.OpenSubKey(RunKeyPath, false);
            return (k?.GetValue(AutoStartValueName) as string) ?? "";
        }
        catch { return ""; }
    }

    public static bool GetAutoStart() => !string.IsNullOrWhiteSpace(GetAutoStartRaw());

    /// <summary>设置自启。返回 true 表示写注册表成功；message 里是给用户看的提示。</summary>
    public static bool SetAutoStart(bool enable, out string message)
    {
        message = "";
        try
        {
            using var k = Registry.CurrentUser.OpenSubKey(RunKeyPath, true);
            if (k == null)
            {
                message = "打开注册表 Run 项失败";
                return false;
            }
            if (enable) k.SetValue(AutoStartValueName, AutoStartCommand());
            else k.DeleteValue(AutoStartValueName, false);
        }
        catch (Exception ex)
        {
            message = "写注册表失败：" + ex.Message;
            return false;
        }

        if (enable)
        {
            var taskMsg = CleanupLegacyTask();
            if (!string.IsNullOrEmpty(taskMsg)) message = taskMsg;
        }
        return true;
    }

    public static void SetAutoStart(bool enable) => SetAutoStart(enable, out _);

    public static bool HasLegacyTask()
    {
        try
        {
            var psi = new ProcessStartInfo("schtasks", $"/query /tn \"{LegacyTaskName}\"")
            { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true };
            using var p = Process.Start(psi);
            p?.WaitForExit(3000);
            return p?.ExitCode == 0;
        }
        catch { return false; }
    }

    /// <summary>清理 v3.0.1 的计划任务。返回提示文本（空 = 已干净/无需处理）。</summary>
    public static string CleanupLegacyTask()
    {
        try
        {
            var psi = new ProcessStartInfo("schtasks", $"/delete /tn \"{LegacyTaskName}\" /f")
            { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true };
            using var p = Process.Start(psi);
            p?.WaitForExit(5000);
            if ((p?.ExitCode ?? -1) == 0) return "已清理旧版计划任务";
        }
        catch { }

        if (HasLegacyTask())
            return $"⚠️ 旧版计划任务「{LegacyTaskName}」还在，它会开机拉起旧程序抢占 5000 端口。\n"
                 + $"请用**管理员** PowerShell 执行一次：\n    schtasks /delete /tn \"{LegacyTaskName}\" /f";
        return "";
    }

    // ---------------------------------------------------------------- 工具
    public static List<string> GetLocalIPs()
    {
        var ips = new List<string>();
        try
        {
            foreach (var ip in System.Net.Dns.GetHostEntry(System.Net.Dns.GetHostName()).AddressList)
                if (ip.AddressFamily == System.Net.Sockets.AddressFamily.InterNetwork &&
                    !System.Net.IPAddress.IsLoopback(ip))
                    ips.Add(ip.ToString());
        }
        catch { }
        if (ips.Count == 0) ips.Add("127.0.0.1");
        return ips;
    }

    public static Icon GetAppIcon()
    {
        var bmp = new Bitmap(32, 32);
        using var g = Graphics.FromImage(bmp);
        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
        using var brush = new SolidBrush(Color.FromArgb(0xA6, 0xE3, 0xA1));
        g.FillEllipse(brush, 2, 2, 28, 28);
        using var pen = new Pen(Color.FromArgb(0x1E, 0x1E, 0x2E), 2);
        g.DrawEllipse(pen, 2, 2, 28, 28);
        using var font = new Font("Segoe UI", 14, FontStyle.Bold);
        using var textBrush = new SolidBrush(Color.FromArgb(0x1E, 0x1E, 0x2E));
        var sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center };
        g.DrawString("S", font, textBrush, new RectangleF(0, 0, 32, 32), sf);
        return Icon.FromHandle(bmp.GetHicon());
    }
}
