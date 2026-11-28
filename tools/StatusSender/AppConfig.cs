namespace StatusSender;

/// <summary>
/// v4 配置：**没有规则表**（规则在 v3 里，v4 改为"只报事实"，判断交给 AstrBot 插件端）。
/// </summary>
public class AppConfig
{
    /// <summary>HTTP 服务端口</summary>
    public int server_port { get; set; } = 5000;

    /// <summary>采集间隔（秒）。建议 2~3 秒，太慢会漏掉短暂的窗口切换</summary>
    public int check_interval { get; set; } = 3;

    /// <summary>开机自启（写 Windows 任务计划）</summary>
    public bool auto_start { get; set; } = false;

    /// <summary>启动后直接进托盘，不显示窗口</summary>
    public bool start_minimized { get; set; } = false;

    /// <summary>
    /// 过渡期兼容：额外输出旧版字段 <c>status</c>（一句话），
    /// 让尚未升级的 v3.0.4 插件仍能工作。插件端升级后可关掉。
    /// </summary>
    public bool compat_legacy_status { get; set; } = true;

    // ================================================================
    //  自愈（v4.0.2）
    //
    //  背景（2026-10-13 实测事故）：采集循环在某次采集里永久卡住（WinRT 媒体会话 /
    //  窗口标题），HTTP 还在正常响应，但 Latest 快照从此冻结在卡死那一刻 —— 对插件端
    //  表现为"在线但 5 小时没有任何新事件"，整条链路静默。这里加看门狗兜住它。
    // ================================================================

    /// <summary>采集看门狗开关。关掉就退回 v4.0.1 的行为（卡死即永久卡死）</summary>
    public bool watchdog_enable { get; set; } = true;

    /// <summary>多久没有**成功采集**就判定卡死并重建采集循环（秒，最小 10）</summary>
    public int stall_soft_sec { get; set; } = 30;

    /// <summary>连续重建多少次仍没恢复 → 重启自身进程（重启前先放开端口）</summary>
    public int stall_restart_after { get; set; } = 3;

    /// <summary>媒体采集（WinRT GSMTC）单项超时（毫秒）。超时就当"没有媒体"，并退避 60 秒</summary>
    public int media_timeout_ms { get; set; } = 2000;

    /// <summary>
    /// **媒体会话查询间隔（秒）**，默认 60（v4.0.4）。
    ///
    /// 背景：媒体接口被高频访问打死过一次（见 README §8.8），所以除了"管理器只申请一次"，
    /// 会话查询本身也节流：两次查询之间**复用上次结果**（状态没变，插件端的媒体指纹也一样，
    /// 不会重复注入）。想更实时可以调小（最小 5 秒），但没必要 —— 歌名晚 1 分钟上报不影响判断。
    /// </summary>
    public int media_poll_sec { get; set; } = 60;

    public static AppConfig CreateDefault() => new();

    public static string ResolvePath()
    {
        var p = Path.Combine(AppContext.BaseDirectory, "config.json");
        if (File.Exists(p)) return p;
        return Path.Combine(Directory.GetCurrentDirectory(), "config.json");
    }
}
