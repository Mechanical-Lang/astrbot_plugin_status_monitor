using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json.Serialization;
using Windows.Media.Control;

namespace StatusSender;

// ============================================================================
//  数据模型 —— v4 原则：游戏端**只报"是什么"，不报"多久"**。
//  所有时间累计一律由 AstrBot 插件端自己从 0 开始计。
// ============================================================================

public sealed class ForegroundInfo
{
    public string proc { get; set; } = "";
    public string title { get; set; } = "";

    /// <summary>窗口状态：fullscreen（铺满整个显示器，独占/无边框全屏都算）｜
    /// maximized（右上角最大化）｜ windowed（普通窗口）。**只是事实，措辞交给 LLM。**</summary>
    public string window { get; set; } = "windowed";
}

public sealed class AppInfo
{
    public string proc { get; set; } = "";
    public string title { get; set; } = "";
    public bool foreground { get; set; }
    /// <summary>Z 序（0 = 最前）≈ 最近使用顺序</summary>
    public int z_index { get; set; }
}

public sealed class MediaInfo
{
    public string app { get; set; } = "";
    public string title { get; set; } = "";
    public string artist { get; set; } = "";
    public string album { get; set; } = "";
    public string status { get; set; } = "";   // Playing / Paused / Stopped
    public double position_sec { get; set; }
    public double duration_sec { get; set; }
}

public sealed class EventInfo
{
    public long id { get; set; }
    public long ts { get; set; }
    /// <summary>app_start | display_on | display_off | lock_set | lock_clear</summary>
    public string kind { get; set; } = "";
    public string proc { get; set; } = "";
    public string title { get; set; } = "";

    /// <summary>
    /// **切换那一刻的窗口状态**：fullscreen / maximized / windowed。
    /// 只作为事实上报，**不写"开始玩"或"在看"这类措辞** —— 由 LLM 自己判断这是什么活动。
    /// 这样也就不需要任何"游戏名单"，也不存在"认不出窗口化游戏"的问题。
    /// </summary>
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? window { get; set; } = "windowed";
}

public class Snapshot
{
    public bool online { get; set; } = true;
    public long ts { get; set; }
    public ForegroundInfo? foreground { get; set; }
    public string fg_source { get; set; } = "none";
    public List<AppInfo> apps { get; set; } = new();
    public List<MediaInfo> media { get; set; } = new();
    public long input_idle_sec { get; set; }
    public bool session_locked { get; set; }
    public string display_state { get; set; } = "unknown";

    /// <summary>手动锁定文案（空 = 未锁定）。保留为**事实字段**，由插件决定怎么用。</summary>
    public string manual_lock { get; set; } = "";
}

// ============================================================================
//  传感器：采集 + 事件日志（带游标）
// ============================================================================
public sealed class Sensor
{
    // ---------------------------------------------------------------- 状态
    private readonly List<EventInfo> _eventLog = new();
    private readonly Dictionary<string, long> _lastAnnounced = new(StringComparer.OrdinalIgnoreCase);
    private long _eventId;
    private string _activeProc = "";
    private string _lastLock = "";

    /// <summary>是否已完成首次采样。首次只"记录"当前前台，**不产出事件**——
    /// 否则程序一启动就会把"当时恰好在前台的窗口"误报成"启动"。实测确认过这个假事件。</summary>
    private bool _seeded;

    /// <summary>上一次已知的显示器状态。首次拿到状态（unknown → x）不产出事件，只记录。</summary>
    private string _prevDisplayState = "unknown";

    private const int ReannounceWindowSec = 60;   // 同一应用 60 秒内不重复报"启动"

    // 显示器电源状态（消息线程写入，采集循环消费）
    private volatile string _displayState = "unknown";
    private volatile bool _displayEventPending;
    private volatile int _displayChangedAt;
    private WndProcDelegate? _wndProcKeepAlive;

    // 媒体采集的观测/退避状态（v4.0.2 起；v4.0.3 拆成"哪一步坏"）
    private long _mediaTimeouts;
    private long _mediaSkips;
    private long _mediaBackoffUntil;      // unix 秒；在此之前跳过媒体采集
    private long _mediaMgrTimeouts;       // RequestAsync 超时次数
    private long _mediaPropTimeouts;      // 单会话属性读取超时次数
    private long _mediaErrors;            // 媒体采集异常次数
    private volatile string _mediaLastError = "";
    private GlobalSystemMediaTransportControlsSessionManager? _mediaMgr;   // ★ 缓存的管理器
    private List<MediaInfo> _mediaCache = new();   // 上次采样结果（节流期间复用，v4.0.4）
    private long _mediaSampledAtUnix;              // 上次**真正查询**媒体的时刻（unix 秒）
    private long _mediaThrottled;                  // 因为节流而没去查询的次数

    public long Cursor => Interlocked.Read(ref _eventId);
    public string DisplayState => _displayState;

    /// <summary>媒体采集累计超时次数（整轮兜底超时）</summary>
    public long MediaTimeouts => Interlocked.Read(ref _mediaTimeouts);

    /// <summary>因为上一次超时退避而跳过媒体采集的次数</summary>
    public long MediaSkips => Interlocked.Read(ref _mediaSkips);

    /// <summary>取会话管理器（RequestAsync）超时次数 —— 这个涨说明媒体接口本身不返回</summary>
    public long MediaMgrTimeouts => Interlocked.Read(ref _mediaMgrTimeouts);

    /// <summary>单个会话标题/歌手读超时次数 —— 这个涨说明是某个播放器的会话卡住</summary>
    public long MediaPropTimeouts => Interlocked.Read(ref _mediaPropTimeouts);

    /// <summary>媒体采集异常次数</summary>
    public long MediaErrors => Interlocked.Read(ref _mediaErrors);

    /// <summary>最后一次媒体错误（在 /status 里能看到，便于远程判断）</summary>
    public string MediaLastError => _mediaLastError;

    /// <summary>会话管理器是否已缓存（缓存后就不再反复 RequestAsync）</summary>
    public bool MediaManagerCached => _mediaMgr != null;

    /// <summary>当前这份媒体信息是几秒前采的（节流期间会一直变大，v4.0.4）</summary>
    public double MediaAgeSec
    {
        get
        {
            long t = Interlocked.Read(ref _mediaSampledAtUnix);
            return t == 0 ? -1 : DateTimeOffset.UtcNow.ToUnixTimeSeconds() - t;
        }
    }

    /// <summary>因为"媒体查询间隔"节流而跳过的次数（v4.0.4）</summary>
    public long MediaThrottled => Interlocked.Read(ref _mediaThrottled);

    public IReadOnlyList<EventInfo> EventsSince(long cursor)
    {
        lock (_eventLog) return _eventLog.Where(e => e.id > cursor).ToList();
    }

    // ---------------------------------------------------------------- P/Invoke
    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    private delegate IntPtr WndProcDelegate(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr hWnd);
    // 注意：**不要用 GetWindowText / GetWindowTextLength**——对方窗口不响应消息时它们会把
    // 采集线程一起挂住（v4.0.2 实测事故的元凶之一）。统一走 SendMessageTimeout + SMTO_ABORTIFHUNG。
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr SendMessageTimeoutW(IntPtr hWnd, uint msg, IntPtr wParam, StringBuilder lParam,
        uint fuFlags, uint uTimeout, out IntPtr lpdwResult);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern IntPtr GetShellWindow();
    [DllImport("user32.dll")] private static extern IntPtr GetAncestor(IntPtr hWnd, uint flags);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] private static extern IntPtr MonitorFromWindow(IntPtr hWnd, uint flags);
    [DllImport("user32.dll")] private static extern bool GetMonitorInfoW(IntPtr hMonitor, ref MONITORINFO mi);
    [DllImport("user32.dll")] private static extern int GetWindowLongW(IntPtr hWnd, int index);
    [DllImport("user32.dll")] private static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);
    [DllImport("user32.dll")] private static extern bool IsZoomed(IntPtr hWnd);
    [DllImport("dwmapi.dll")] private static extern int DwmGetWindowAttribute(IntPtr hWnd, int attr, out int value, int size);

    [StructLayout(LayoutKind.Sequential)]
    private struct WNDCLASS
    {
        public uint style;
        public WndProcDelegate lpfnWndProc;
        public int cbClsExtra, cbWndExtra;
        public IntPtr hInstance, hIcon, hCursor, hbrBackground;
        [MarshalAs(UnmanagedType.LPWStr)] public string lpszMenuName;
        [MarshalAs(UnmanagedType.LPWStr)] public string lpszClassName;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MSG
    {
        public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam;
        public uint time; public int pt_x, pt_y;
    }

    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)] private static extern ushort RegisterClassW(ref WNDCLASS lpWndClass);
    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern IntPtr CreateWindowExW(uint dwExStyle, string lpClassName, string lpWindowName,
        uint dwStyle, int x, int y, int w, int h, IntPtr hWndParent, IntPtr hMenu, IntPtr hInstance, IntPtr lpParam);
    [DllImport("user32.dll")] private static extern IntPtr DefWindowProcW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] private static extern int GetMessageW(out MSG msg, IntPtr hWnd, uint min, uint max);
    [DllImport("user32.dll")] private static extern bool TranslateMessage(ref MSG msg);
    [DllImport("user32.dll")] private static extern IntPtr DispatchMessageW(ref MSG msg);
    [DllImport("user32.dll")] private static extern IntPtr RegisterPowerSettingNotification(IntPtr hRecipient, ref Guid powerSettingGuid, uint flags);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr GetModuleHandleW(string? lpModuleName);

    private const uint GA_ROOTOWNER = 3;
    private const uint MONITOR_DEFAULTTONEAREST = 2;
    private const int GWL_EXSTYLE = -20;
    private const int WS_EX_TOOLWINDOW = 0x00000080;
    private const int DWMWA_CLOAKED = 14;
    private const int WM_POWERBROADCAST = 0x0218;
    private const int PBT_POWERSETTINGCHANGE = 0x8013;
    private const uint DEVICE_NOTIFY_WINDOW_HANDLE = 0;

    // ---- 窗口标题（v4.0.2：带超时的取法，绝不死等挂起的窗口）----
    private const uint WM_GETTEXT = 0x000D;
    private const uint SMTO_ABORTIFHUNG = 0x0002;
    private const int TitleTimeoutMs = 250;     // 单个窗口最多等 250ms
    private const int TitleBufferChars = 512;

    // ---- 媒体采集超时/退避/节流（v4.0.2 起逐步加固）----
    private const int MediaBackoffSec = 60;          // 媒体超时后跳过媒体采集的时长
    private const int MediaTimeoutMinMs = 200;       // 配置值被夹在这个范围内
    private const int MediaTimeoutMaxMs = 20000;
    private const int MediaPollMinSec = 5;           // 媒体会话查询间隔（秒）的夹取范围（v4.0.4）
    private const int MediaPollMaxSec = 600;

    private static readonly Guid GUID_CONSOLE_DISPLAY_STATE = new("6FE69556-704A-47A0-8F24-C28D936FDA47");
    private static readonly Guid GUID_SESSION_DISPLAY_STATUS = new("2B84C20E-AD23-4DDF-93DB-05FFBD7EFCA5");

    [StructLayout(LayoutKind.Sequential)] private struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] private struct LASTINPUTINFO { public uint cbSize, dwTime; }
    [StructLayout(LayoutKind.Sequential)] private struct MONITORINFO { public int cbSize; public RECT rcMonitor, rcWork; public uint dwFlags; }

    // ---------------------------------------------------------------- 显示器电源
    /// <summary>起消息线程注册"显示器电源状态"通知（你的机器只关显示器不锁屏，这个比锁屏有用）。</summary>
    public void StartDisplayMonitor()
    {
        var thread = new Thread(() =>
        {
            try
            {
                _wndProcKeepAlive = WndProc;
                const string cls = "StatusSenderPowerWnd";
                var wc = new WNDCLASS
                {
                    lpfnWndProc = _wndProcKeepAlive,
                    hInstance = GetModuleHandleW(null),
                    lpszClassName = cls,
                };
                RegisterClassW(ref wc);

                IntPtr hwnd = CreateWindowExW(0, cls, "", 0, 0, 0, 0, 0,
                    new IntPtr(-3), IntPtr.Zero, GetModuleHandleW(null), IntPtr.Zero);  // HWND_MESSAGE
                if (hwnd == IntPtr.Zero) return;

                var g1 = GUID_CONSOLE_DISPLAY_STATE;
                var g2 = GUID_SESSION_DISPLAY_STATUS;
                RegisterPowerSettingNotification(hwnd, ref g1, DEVICE_NOTIFY_WINDOW_HANDLE);
                RegisterPowerSettingNotification(hwnd, ref g2, DEVICE_NOTIFY_WINDOW_HANDLE);

                while (GetMessageW(out MSG msg, IntPtr.Zero, 0, 0) > 0)
                {
                    TranslateMessage(ref msg);
                    DispatchMessageW(ref msg);
                }
            }
            catch { }
        })
        { IsBackground = true, Name = "power-notify" };
        thread.Start();
    }

    private IntPtr WndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        if (msg == WM_POWERBROADCAST && (uint)wParam == PBT_POWERSETTINGCHANGE && lParam != IntPtr.Zero)
        {
            try
            {
                var guid = Marshal.PtrToStructure<Guid>(lParam);
                uint len = (uint)Marshal.ReadInt32(lParam, 16);
                const int dataOffset = 20;
                string? newState = null;

                if (guid == GUID_CONSOLE_DISPLAY_STATE && len >= 1)
                {
                    newState = Marshal.ReadByte(lParam, dataOffset) switch
                    {
                        0 => "off", 1 => "on", 2 => "dimmed", _ => "unknown",
                    };
                }
                else if (guid == GUID_SESSION_DISPLAY_STATUS && len >= 4)
                {
                    newState = (uint)Marshal.ReadInt32(lParam, dataOffset) == 0 ? "off" : "on";
                }

                if (newState != null && newState != _displayState)
                {
                    _displayState = newState;
                    _displayChangedAt = (int)DateTimeOffset.UtcNow.ToUnixTimeSeconds();
                    _displayEventPending = true;
                }
            }
            catch { }
        }
        return DefWindowProcW(hWnd, msg, wParam, lParam);
    }

    // ---------------------------------------------------------------- 采集
    public async Task<Snapshot> CollectAsync()
    {
        long now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        IntPtr fg = GetForegroundWindow();

        var windows = EnumAppWindows();
        var fgPid = (uint)0;
        string fgSource = "none";
        if (fg != IntPtr.Zero)
        {
            GetWindowThreadProcessId(fg, out fgPid);
            if (fgPid != 0) fgSource = "foreground";
        }
        // 兜底：GetForegroundWindow() 在锁屏 / RDP / 分离桌面下会返回 0，
        // 此时用 Z 序最靠前的窗口作为"最前面"。
        if (fgPid == 0 && windows.Count > 0)
        {
            var top = windows.OrderBy(kv => kv.Value.z).First();
            fgPid = (uint)top.Key;
            fg = top.Value.hwnd;
            fgSource = "zorder";
        }

        // 按**应用名**合并（与任务管理器「应用」一致）：同名多进程/多窗口只出一条
        var byName = new Dictionary<string, (string title, int z, bool fg)>(StringComparer.OrdinalIgnoreCase);
        foreach (var (pid, info) in windows)
        {
            var (procName, title, zIdx, _) = info;
            bool isFg = pid == fgPid;
            if (byName.TryGetValue(procName, out var cur))
                byName[procName] = (
                    title.Length > cur.title.Length ? title : cur.title,
                    Math.Min(cur.z, zIdx),
                    cur.fg || isFg);
            else
                byName[procName] = (title, zIdx, isFg);
        }

        var apps = byName.Select(kv => new AppInfo
        {
            proc = kv.Key,
            title = kv.Value.title,
            foreground = kv.Value.fg,
            z_index = kv.Value.z,
        }).ToList();
        apps.Sort((x, y) =>
        {
            int c = y.foreground.CompareTo(x.foreground);
            return c != 0 ? c : x.z_index.CompareTo(y.z_index);
        });

        // 前台详情 + "启动/开始玩"事件
        ForegroundInfo? fgInfo = null;
        if (fg != IntPtr.Zero && fgPid != 0)
        {
            string fgProc = SafeProcName((int)fgPid);
            string fgTitle = GetTitle(fg);
            string fgWindow = WindowMode(fg);

            if (!string.IsNullOrEmpty(fgProc) && fgProc != _activeProc)
            {
                long prev = _lastAnnounced.TryGetValue(fgProc, out long pa) ? pa : 0;
                bool suppress = now - prev < ReannounceWindowSec;   // 抑制 alt-tab 抖动
                bool firstEver = !_seeded;                          // 首次采样只记录，不报事件

                _activeProc = fgProc;
                if (!firstEver && !suppress)
                {
                    _lastAnnounced[fgProc] = now;
                    // 事件带上"切换那一刻的窗口状态" —— 只报事实，措辞交给 LLM
                    PushEvent("app_start", fgProc, fgTitle, now, fgWindow);
                }
            }

            fgInfo = new ForegroundInfo
            {
                proc = fgProc,
                title = fgTitle,
                window = fgWindow,
            };
        }

        long idleSec = 0;
        var lii = new LASTINPUTINFO { cbSize = (uint)Marshal.SizeOf<LASTINPUTINFO>() };
        if (GetLastInputInfo(ref lii))
            idleSec = (uint)((uint)Environment.TickCount - lii.dwTime) / 1000;

        if (_displayEventPending)
        {
            _displayEventPending = false;
            var cur = _displayState;
            // 只在"两个已知状态之间发生真实变化"时报事件；首次拿到状态只是记录
            if (_prevDisplayState != "unknown" && _prevDisplayState != cur)
                PushEvent(cur == "off" ? "display_off" : "display_on", "", "",
                          _displayChangedAt == 0 ? now : _displayChangedAt);
            _prevDisplayState = cur;
        }

        // 手动锁定变化 → 产出事件（锁定是**最高优先级**：锁定期间采样事件不注入；
        // 由插件端按此语义处理，游戏端只负责把变化如实报出来）
        var lockNow = Program.ManualLockStatus ?? "";
        if (lockNow != _lastLock)
        {
            _lastLock = lockNow;
            if (string.IsNullOrEmpty(lockNow)) PushEvent("lock_clear", "", "", now);
            else PushEvent("lock_set", "", lockNow, now);
        }

        var snap = new Snapshot
        {
            ts = now,
            foreground = fgInfo,
            fg_source = fgInfo == null ? "none" : fgSource,
            apps = apps,
            media = await CollectMediaAsync(),
            input_idle_sec = idleSec,
            session_locked = IsSessionLocked(),
            display_state = _displayState,
            manual_lock = Program.ManualLockStatus ?? "",
        };

        _seeded = true;   // 首次采样完成；之后的前台变化才是真事件
        return snap;
    }

    /// <summary>
    /// 媒体采集：**节流 + 管理器复用 + 每一步限时 + 失败退避**（v4.0.4）。
    ///
    /// 教训链（2026-10-13/14 实测）：
    ///   · 老版**每轮采集都 RequestAsync()**（3 秒一次、一天近三万次）→ 媒体接口被打死，永不返回；
    ///     这既是"采集永久卡死"的元凶，也是"歌名一直读不到"的原因。
    ///   · v4.0.3 改成"管理器取一次长期复用" + 每步限时 + `/mediadiag` 自检。
    ///   · v4.0.4 再把**会话查询本身**节流到 `media_poll_sec`（默认 60 秒）一次：
    ///     两次查询之间**复用上次结果**（关键：不能返回空，否则插件端会以为歌"消失又出现"，
    ///     每分钟重报一次）。想更实时可调小，最小 5 秒。
    /// </summary>
    private async Task<List<MediaInfo>> CollectMediaAsync()
    {
        long nowSec = DateTimeOffset.UtcNow.ToUnixTimeSeconds();

        // ① 节流：媒体会话查询最多 media_poll_sec 秒一次
        int pollSec = Math.Clamp(Program.Cfg.media_poll_sec, MediaPollMinSec, MediaPollMaxSec);
        long sampledAt = Interlocked.Read(ref _mediaSampledAtUnix);
        if (sampledAt > 0 && nowSec - sampledAt < pollSec)
        {
            Interlocked.Increment(ref _mediaThrottled);
            return _mediaCache;
        }

        // ② 上一次失败后的退避（失败时缓存已被清空，所以这里返回的也是空）
        if (nowSec < Interlocked.Read(ref _mediaBackoffUntil))
        {
            Interlocked.Increment(ref _mediaSkips);
            return _mediaCache;
        }

        return await SampleMediaAsync();
    }

    /// <summary>真正去查询一次媒体（节流/退避判断在外面；/mediadiag 会绕过节流直接调它）。</summary>
    private async Task<List<MediaInfo>> SampleMediaAsync()
    {
        long nowSec = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        int stepMs = Math.Clamp(Program.Cfg.media_timeout_ms, MediaTimeoutMinMs, MediaTimeoutMaxMs);

        var task = CollectMediaCoreAsync(stepMs);
        var done = await Task.WhenAny(task, Task.Delay(stepMs * 2 + 1000));   // 整体兜底
        if (done != task)
        {
            Interlocked.Increment(ref _mediaTimeouts);
            Interlocked.Exchange(ref _mediaBackoffUntil, nowSec + MediaBackoffSec);
            Interlocked.Exchange(ref _mediaSampledAtUnix, nowSec);
            _mediaCache = new List<MediaInfo>();
            return _mediaCache;
        }

        try
        {
            var list = await task;
            _mediaCache = list;
            Interlocked.Exchange(ref _mediaSampledAtUnix, nowSec);
            return list;
        }
        catch (Exception ex)
        {
            Interlocked.Increment(ref _mediaErrors);
            _mediaLastError = $"采集整体异常: {ex.GetType().Name}: {ex.Message}";
            Interlocked.Exchange(ref _mediaBackoffUntil, nowSec + MediaBackoffSec);
            Interlocked.Exchange(ref _mediaSampledAtUnix, nowSec);
            _mediaCache = new List<MediaInfo>();
            return _mediaCache;
        }
    }

    private async Task<List<MediaInfo>> CollectMediaCoreAsync(int stepMs)
    {
        var list = new List<MediaInfo>();

        var mgr = await GetMediaManagerAsync(stepMs);
        if (mgr == null) return list;

        IReadOnlyList<GlobalSystemMediaTransportControlsSession> sessions;
        try { sessions = mgr.GetSessions(); }
        catch (Exception ex) { RecordMediaError("GetSessions", ex); return list; }

        foreach (var session in sessions)
        {
            var mi = await ReadSessionAsync(session, stepMs);
            if (mi != null) list.Add(mi);
        }

        list.Sort((a, b) =>
        {
            int c = (b.status == "Playing" ? 1 : 0).CompareTo(a.status == "Playing" ? 1 : 0);
            return c != 0 ? c : string.CompareOrdinal(a.app, b.app);
        });
        return list;
    }

    /// <summary>取会话管理器：**取到就缓存**，之后每次采集只调 GetSessions()，不再反复 RequestAsync。</summary>
    private async Task<GlobalSystemMediaTransportControlsSessionManager?> GetMediaManagerAsync(int timeoutMs)
    {
        var cached = _mediaMgr;
        if (cached != null) return cached;

        var t = RequestManagerAsync();
        if (await Task.WhenAny(t, Task.Delay(timeoutMs)) != t)
        {
            Interlocked.Increment(ref _mediaMgrTimeouts);
            RecordMediaError("RequestAsync", new TimeoutException($"{timeoutMs}ms 未返回"));
            return null;
        }

        var mgr = await t;
        if (mgr != null)
        {
            _mediaMgr = mgr;                       // ★ 缓存：这一句就是"一天三万次"变"一次"
            Program.Log("🎵 媒体会话管理器已取得并缓存（之后不再反复 RequestAsync）");
        }
        return mgr;
    }

    private static async Task<GlobalSystemMediaTransportControlsSessionManager?> RequestManagerAsync()
    {
        try { return await GlobalSystemMediaTransportControlsSessionManager.RequestAsync(); }
        catch (Exception ex) { RecordMediaErrorStatic("RequestAsync", ex); return null; }
    }

    /// <summary>读单个会话：每一步各自限时；属性读不出来就只报"应用 + 播放状态"，不至于整条丢。</summary>
    private async Task<MediaInfo?> ReadSessionAsync(GlobalSystemMediaTransportControlsSession session, int timeoutMs)
    {
        string app;
        try { app = session.SourceAppUserModelId ?? ""; }
        catch (Exception ex) { RecordMediaError("SourceAppUserModelId", ex); return null; }

        string status = "";
        try { status = session.GetPlaybackInfo()?.PlaybackStatus.ToString() ?? ""; }
        catch (Exception ex) { RecordMediaError("GetPlaybackInfo", ex); }

        string title = "", artist = "", album = "";
        var propsTask = ReadPropsAsync(session);
        if (await Task.WhenAny(propsTask, Task.Delay(timeoutMs)) == propsTask)
        {
            var props = await propsTask;
            if (props != null)
            {
                title = props.Title ?? "";
                artist = props.Artist ?? "";
                album = props.AlbumTitle ?? "";
            }
        }
        else
        {
            Interlocked.Increment(ref _mediaPropTimeouts);
            RecordMediaError("TryGetMediaPropertiesAsync", new TimeoutException($"{timeoutMs}ms 未返回"));
        }

        double pos = 0, dur = 0;
        try
        {
            var tl = session.GetTimelineProperties();
            pos = Math.Round(tl?.Position.TotalSeconds ?? 0);
            dur = Math.Round(tl?.EndTime.TotalSeconds ?? 0);
        }
        catch (Exception ex) { RecordMediaError("GetTimelineProperties", ex); }

        return new MediaInfo
        {
            app = app,
            title = title,
            artist = artist,
            album = album,
            status = status,
            position_sec = pos,
            duration_sec = dur,
        };
    }

    private static async Task<GlobalSystemMediaTransportControlsSessionMediaProperties?> ReadPropsAsync(
        GlobalSystemMediaTransportControlsSession session)
    {
        try { return await session.TryGetMediaPropertiesAsync(); }
        catch (Exception ex) { RecordMediaErrorStatic("TryGetMediaPropertiesAsync", ex); return null; }
    }

    private void RecordMediaError(string step, Exception ex)
    {
        Interlocked.Increment(ref _mediaErrors);
        _mediaLastError = $"{step}: {ex.GetType().Name}: {ex.Message}";
        if (ex is TimeoutException) Program.Log($"🎵 媒体采集：{_mediaLastError}");
    }

    private static void RecordMediaErrorStatic(string step, Exception ex)
    {
        // 静态路径（RequestAsync / 属性读取）只记最后一次错误，实例计数由调用方累加
        _lastStaticMediaError = $"{step}: {ex.GetType().Name}: {ex.Message}";
    }

    private static volatile string _lastStaticMediaError = "";

    // ==================================================================
    //  媒体自检（GET /mediadiag）——把"到底卡在哪一步"远程暴露出来
    // ==================================================================
    private static long _diagAtTicks;
    private static Dictionary<string, object?>? _diagCache;

    /// <summary>
    /// 逐步体检媒体接口，每步都限时。给 /mediadiag 用；30 秒内复用上一次结果，
    /// 免得反复体检把本来就有病的接口再打死。
    /// </summary>
    public async Task<Dictionary<string, object?>> MediaDiagAsync()
    {
        if (_diagCache != null
            && DateTime.UtcNow.Ticks - Interlocked.Read(ref _diagAtTicks) < 30 * TimeSpan.TicksPerSecond)
        {
            var cached = new Dictionary<string, object?>(_diagCache) { ["cached"] = true };
            return cached;
        }

        int stepMs = Math.Clamp(Program.Cfg.media_timeout_ms, MediaTimeoutMinMs, MediaTimeoutMaxMs);
        var report = new Dictionary<string, object?>
        {
            ["cached"] = false,
            ["check_interval"] = Program.Cfg.check_interval,
            ["media_timeout_ms"] = stepMs,
            ["media_poll_sec"] = Math.Clamp(Program.Cfg.media_poll_sec, MediaPollMinSec, MediaPollMaxSec),
            ["manager_cached"] = _mediaMgr != null,
            ["counters"] = new Dictionary<string, object?>
            {
                ["overall_timeouts"] = Interlocked.Read(ref _mediaTimeouts),
                ["manager_timeouts"] = Interlocked.Read(ref _mediaMgrTimeouts),
                ["property_timeouts"] = Interlocked.Read(ref _mediaPropTimeouts),
                ["errors"] = Interlocked.Read(ref _mediaErrors),
                ["backoff_skips"] = Interlocked.Read(ref _mediaSkips),
                ["throttled"] = Interlocked.Read(ref _mediaThrottled),
                ["last_error"] = _mediaLastError,
                ["last_static_error"] = _lastStaticMediaError,
            },
        };

        // ⓪ 强制刷新一次真实采样（绕过节流）：诊断要的是"现在到底行不行"，
        //    顺便把 /status 用的缓存与"媒体年龄"一起更新掉
        var fresh = await SampleMediaAsync();
        report["fresh_sample"] = fresh.Select(m => (object?)new Dictionary<string, object?>
        {
            ["app"] = m.app, ["title"] = m.title, ["artist"] = m.artist, ["status"] = m.status,
        }).ToList();

        var steps = new Dictionary<string, object?>();

        // ① 取管理器（带缓存：已缓存就直接说"复用"）
        bool hadCache = _mediaMgr != null;
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var mgr = await GetMediaManagerAsync(stepMs);
        sw.Stop();
        steps["GetManager(cached_or_new)"] = new Dictionary<string, object?>
        {
            ["ok"] = mgr != null,
            ["ms"] = sw.ElapsedMilliseconds,
            ["reused_cache"] = hadCache,
        };

        // ② 在专用 STA 线程里另试一次 RequestAsync（有些机器上 MTA 会挂、STA 正常）
        steps["RequestAsync(STA线程)"] = DiagRequestOnSta(stepMs);

        // ③ 会话列表 + 每个会话的每一步
        var sessions = new List<Dictionary<string, object?>>();
        if (mgr != null)
        {
            sw.Restart();
            try
            {
                var all = mgr.GetSessions();
                sw.Stop();
                steps["GetSessions"] = new Dictionary<string, object?>
                {
                    ["ok"] = true, ["ms"] = sw.ElapsedMilliseconds, ["count"] = all.Count,
                };

                foreach (var s in all)
                {
                    var one = new Dictionary<string, object?>();
                    try { one["app"] = s.SourceAppUserModelId ?? ""; }
                    catch (Exception ex) { one["app_error"] = ex.Message; }

                    sw.Restart();
                    try
                    {
                        one["status"] = s.GetPlaybackInfo()?.PlaybackStatus.ToString() ?? "";
                        one["playback_ok"] = true;
                    }
                    catch (Exception ex) { one["playback_ok"] = false; one["playback_error"] = ex.Message; }
                    one["playback_ms"] = sw.ElapsedMilliseconds;

                    var pt = ReadPropsAsync(s);
                    sw.Restart();
                    if (await Task.WhenAny(pt, Task.Delay(stepMs)) == pt)
                    {
                        var props = await pt;
                        one["title"] = props?.Title ?? "";
                        one["artist"] = props?.Artist ?? "";
                        one["props_ok"] = props != null;
                    }
                    else
                    {
                        one["props_ok"] = false;
                        one["props_error"] = $"超时（{stepMs}ms 未返回）";
                    }
                    one["props_ms"] = sw.ElapsedMilliseconds;
                    sessions.Add(one);
                }
            }
            catch (Exception ex)
            {
                steps["GetSessions"] = new Dictionary<string, object?>
                {
                    ["ok"] = false, ["ms"] = sw.ElapsedMilliseconds,
                    ["error"] = $"{ex.GetType().Name}: {ex.Message}",
                };
            }
        }

        report["steps"] = steps;
        report["sessions"] = sessions;
        report["verdict"] = BuildDiagVerdict(steps, sessions);

        _diagCache = report;
        Interlocked.Exchange(ref _diagAtTicks, DateTime.UtcNow.Ticks);
        return report;
    }

    private static Dictionary<string, object?> DiagRequestOnSta(int timeoutMs)
    {
        string result = "未完成";
        long ms = 0;
        var th = new Thread(() =>
        {
            var sw = System.Diagnostics.Stopwatch.StartNew();
            try
            {
                var t = GlobalSystemMediaTransportControlsSessionManager.RequestAsync().AsTask();
                if (!t.Wait(timeoutMs))
                {
                    result = $"超时（{timeoutMs}ms 未返回）";
                }
                else if (t.IsFaulted)
                {
                    result = "异常: " + (t.Exception?.GetBaseException().Message ?? "?");
                }
                else
                {
                    result = t.Result == null ? "返回 null" : $"OK，会话数 {t.Result.GetSessions().Count}";
                }
            }
            catch (Exception ex) { result = $"{ex.GetType().Name}: {ex.Message}"; }
            ms = sw.ElapsedMilliseconds;
        })
        { IsBackground = true, Name = "media-diag-sta" };
        try { th.SetApartmentState(ApartmentState.STA); } catch { }
        th.Start();
        th.Join(timeoutMs + 1500);
        return new Dictionary<string, object?> { ["result"] = result, ["ms"] = ms };
    }

    private static string BuildDiagVerdict(Dictionary<string, object?> steps, List<Dictionary<string, object?>> sessions)
    {
        bool mgrOk = steps.TryGetValue("GetManager(cached_or_new)", out var g)
                     && g is Dictionary<string, object?> gd && gd.TryGetValue("ok", out var ok) && ok is true;
        if (!mgrOk) return "❌ 连会话管理器都拿不到（RequestAsync 不返回）→ 媒体接口本身坏了，先重启这台电脑";
        if (sessions.Count == 0) return "✅ 接口正常，但当前没有任何程序在播放（0 个会话）";
        bool anyPropsBad = sessions.Any(s => s.TryGetValue("props_ok", out var p) && p is false);
        if (anyPropsBad) return "⚠️ 能拿到会话，但标题/歌手读不出来（某个播放器的会话卡住了）→ 关掉那个播放器再试";
        return "✅ 媒体接口正常，标题也读得到";
    }

    private void PushEvent(string kind, string proc, string title, long ts, string? window = null)
    {
        lock (_eventLog)
        {
            _eventLog.Add(new EventInfo
            {
                id = ++_eventId,
                ts = ts,
                kind = kind,
                proc = proc,
                title = title,
                window = window,
            });
            if (_eventLog.Count > 200) _eventLog.RemoveAt(0);
        }
    }

    // ---------------------------------------------------------------- 窗口枚举
    /// <summary>枚举"任务管理器 → 应用"范围内的可见顶层窗口，按 PID 分组，并记录 Z 序。</summary>
    private static Dictionary<int, (string proc, string title, int z, IntPtr hwnd)> EnumAppWindows()
    {
        var shell = GetShellWindow();
        var acc = new Dictionary<int, (string proc, string title, int len, int z, IntPtr hwnd)>();
        int z = 0;

        EnumWindows((hWnd, _) =>
        {
            if (hWnd == shell) return true;
            if (!IsWindowVisible(hWnd)) return true;
            if (GetAncestor(hWnd, GA_ROOTOWNER) != hWnd) return true;
            if ((GetWindowLongW(hWnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW) != 0) return true;
            if (DwmGetWindowAttribute(hWnd, DWMWA_CLOAKED, out int cloaked, sizeof(int)) == 0 && cloaked != 0) return true;

            GetWindowThreadProcessId(hWnd, out uint pid);
            if (pid == 0) return true;

            string proc = SafeProcName((int)pid);
            if (string.IsNullOrEmpty(proc)) return true;

            // 标题放在最后取：**它可能超时（250ms）**，没必要为没标题的窗口付这个代价
            string title = GetTitle(hWnd);
            if (string.IsNullOrWhiteSpace(title)) return true;

            int thisZ = z++;
            if (acc.TryGetValue((int)pid, out var cur))
            {
                int bestZ = Math.Min(cur.z, thisZ);
                IntPtr bestHwnd = thisZ < cur.z ? hWnd : cur.hwnd;
                string bestTitle = title.Length > cur.len ? title : cur.title;
                acc[(int)pid] = (proc, bestTitle, Math.Max(cur.len, title.Length), bestZ, bestHwnd);
            }
            else acc[(int)pid] = (proc, title, title.Length, thisZ, hWnd);

            return true;
        }, IntPtr.Zero);

        return acc.ToDictionary(kv => kv.Key, kv => (kv.Value.proc, kv.Value.title, kv.Value.z, kv.Value.hwnd));
    }

    /// <summary>
    /// 取窗口标题：<b>SendMessageTimeout + SMTO_ABORTIFHUNG，最多等 250ms</b>。
    ///
    /// v4.0.1 用的是 <c>GetWindowTextLengthW</c> + <c>GetWindowTextW</c>：窗口（实测是
    /// Minecraft 启动瞬间的窗口）不响应消息时，这两个 API 会把采集线程一起挂住 ——
    /// 采集循环从此不再产出任何快照/事件，而 HTTP 还在正常应答，插件端看到"在线但永远没有新事件"。
    /// 超时/挂起就当作"没标题"，绝不死等。
    /// </summary>
    private static string GetTitle(IntPtr hWnd)
    {
        try
        {
            var sb = new StringBuilder(TitleBufferChars);
            IntPtr ok = SendMessageTimeoutW(hWnd, WM_GETTEXT, new IntPtr(TitleBufferChars - 1), sb,
                SMTO_ABORTIFHUNG, TitleTimeoutMs, out _);
            if (ok == IntPtr.Zero) return "";
            return sb.ToString().Trim();
        }
        catch { return ""; }
    }

    private static string SafeProcName(int pid)
    {
        try { using var p = Process.GetProcessById(pid); return p.ProcessName; }
        catch { return ""; }
    }

    /// <summary>窗口矩形 == 显示器矩形 → 铺满整屏（独占全屏、无边框全屏都满足）。</summary>
    private static bool IsFullscreen(IntPtr hWnd)
    {
        if (!GetWindowRect(hWnd, out RECT r)) return false;
        IntPtr mon = MonitorFromWindow(hWnd, MONITOR_DEFAULTTONEAREST);
        var mi = new MONITORINFO { cbSize = Marshal.SizeOf<MONITORINFO>() };
        if (!GetMonitorInfoW(mon, ref mi)) return false;

        const int tol = 2;
        return Math.Abs(r.Left - mi.rcMonitor.Left) <= tol
            && Math.Abs(r.Top - mi.rcMonitor.Top) <= tol
            && Math.Abs(r.Right - mi.rcMonitor.Right) <= tol
            && Math.Abs(r.Bottom - mi.rcMonitor.Bottom) <= tol;
    }

    /// <summary>窗口状态三档：fullscreen（铺满整屏）｜ maximized（右上角最大化）｜ windowed</summary>
    private static string WindowMode(IntPtr hWnd)
    {
        if (IsFullscreen(hWnd)) return "fullscreen";
        if (IsZoomed(hWnd)) return "maximized";
        return "windowed";
    }

    /// <summary>只统计**本会话**的 LogonUI（跨会话会误判）。</summary>
    private static bool IsSessionLocked()
    {
        try
        {
            int mySession = Process.GetCurrentProcess().SessionId;
            foreach (var p in Process.GetProcessesByName("LogonUI"))
            {
                try { if (p.SessionId == mySession) return true; }
                catch { }
                finally { p.Dispose(); }
            }
        }
        catch { }
        return false;
    }
}
