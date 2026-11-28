using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace StatusSender;

/// <summary>
/// 极简 HTTP 服务。
/// **用 TcpListener 而不是 HttpListener**：后者绑 http://+:port/ 需要管理员权限或 urlacl，
/// 实测普通用户会直接报"无法监听…拒绝访问"。改用 TcpListener 后普通用户即可运行，
/// 因此本程序不再要求管理员权限。
/// </summary>
public sealed class HttpService : IDisposable
{
    private readonly Sensor _sensor;
    private readonly Func<Snapshot?> _latest;
    private readonly Func<AppConfig> _cfg;

    private TcpListener? _listener;
    private CancellationTokenSource? _cts;

    public int Port { get; private set; }
    public bool Running => _listener != null;
    public long ServedRequests;

    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        WriteIndented = false,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        DefaultIgnoreCondition = JsonIgnoreCondition.Never,
    };

    public HttpService(Sensor sensor, Func<Snapshot?> latest, Func<AppConfig> cfg)
    {
        _sensor = sensor;
        _latest = latest;
        _cfg = cfg;
    }

    public bool Start(int port, out string error)
    {
        error = "";
        try
        {
            Stop();
        }
        catch { }

        // v4.0.2：看门狗重启自身时，旧进程刚放开端口，可能还有 TIME_WAIT 残留 → 重试几次
        for (int attempt = 1; attempt <= 5; attempt++)
        {
            try
            {
                var listener = new TcpListener(IPAddress.Any, port);
                try { listener.ExclusiveAddressUse = false; } catch { }   // 允许重启后立刻重绑（内网单机工具，不担心端口被抢）
                listener.Start();
                _listener = listener;
                Port = port;
                _cts = new CancellationTokenSource();
                _ = Task.Run(() => AcceptLoop(listener, _cts.Token));
                if (attempt > 1) Program.Log($"端口 {port} 第 {attempt} 次尝试绑定成功");
                return true;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                _listener = null;
                if (attempt < 5) Thread.Sleep(400);
            }
        }
        return false;
    }

    public void Stop()
    {
        try { _cts?.Cancel(); } catch { }
        try { _listener?.Stop(); } catch { }
        _listener = null;
        _cts = null;
    }

    private async Task AcceptLoop(TcpListener listener, CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            TcpClient client;
            try { client = await listener.AcceptTcpClientAsync(ct); }
            catch { break; }
            _ = Task.Run(() => HandleClient(client));
        }
    }

    private async Task HandleClient(TcpClient client)
    {
        try
        {
            using var ns = client.GetStream();
            var buf = new byte[4096];
            int n = await ns.ReadAsync(buf);
            if (n <= 0) return;

            string reqLine = Encoding.ASCII.GetString(buf, 0, n).Split('\n')[0].Trim();
            var parts = reqLine.Split(' ');
            string path = parts.Length > 1 ? parts[1] : "/";

            long since = -1;
            int qi = path.IndexOf('?');
            if (qi >= 0)
            {
                foreach (var kv in path[(qi + 1)..].Split('&'))
                {
                    var p = kv.Split('=');
                    if (p.Length == 2 && p[0] == "since" && long.TryParse(p[1], out long s)) since = s;
                }
                path = path[..qi];
            }

            int code = 200;
            string body;
            if (path is "/status" or "/" or "/status/")
            {
                body = BuildStatusJson(since);
                Interlocked.Increment(ref ServedRequests);
            }
            else if (path is "/mediadiag" or "/mediadiag/")
            {
                // v4.0.3：媒体自检——逐步限时，把"到底卡在哪一步"从远端就能看出来
                body = JsonSerializer.Serialize(await _sensor.MediaDiagAsync(), JsonOpts);
                Interlocked.Increment(ref ServedRequests);
            }
            else { code = 404; body = "{\"error\":\"not found\"}"; }

            var bodyBytes = Encoding.UTF8.GetBytes(body);
            string header =
                $"HTTP/1.1 {code} {(code == 200 ? "OK" : "Not Found")}\r\n" +
                "Content-Type: application/json; charset=utf-8\r\n" +
                $"Content-Length: {bodyBytes.Length}\r\n" +
                "Access-Control-Allow-Origin: *\r\n" +
                "Connection: close\r\n\r\n";
            await ns.WriteAsync(Encoding.ASCII.GetBytes(header));
            await ns.WriteAsync(bodyBytes);
            await ns.FlushAsync();
        }
        catch { }
        finally { try { client.Close(); } catch { } }
    }

    // ---------------------------------------------------------------- 响应构造
    private sealed class StatusView : Snapshot
    {
        [JsonPropertyName("events_since_cursor")]
        [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
        public List<EventInfo>? events { get; set; }

        [JsonPropertyName("cursor")]
        public long? cursor { get; set; }

        /// <summary>过渡期兼容字段：旧版 v3.0.4 插件只认这个。</summary>
        [JsonPropertyName("status")]
        [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
        public string? legacy_status { get; set; }

        // ---- v4.0.2：新鲜度/自愈观测字段（插件端可以据此把"在线但数据是死的"识别出来）----
        [JsonPropertyName("app_version")] public string? app_version { get; set; }
        [JsonPropertyName("check_interval")] public int? check_interval { get; set; }
        [JsonPropertyName("collect_age_sec")]
        [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
        public double? collect_age_sec { get; set; }
        [JsonPropertyName("collect_stalled")] public bool collect_stalled { get; set; }
        [JsonPropertyName("collector_recoveries")] public long collector_recoveries { get; set; }
        [JsonPropertyName("process_restarts")] public long process_restarts { get; set; }
        [JsonPropertyName("media_timeouts")] public long media_timeouts { get; set; }
        [JsonPropertyName("media_skips")] public long media_skips { get; set; }
        [JsonPropertyName("media_throttled")] public long media_throttled { get; set; }
        [JsonPropertyName("media_age_sec")]
        [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
        public double? media_age_sec { get; set; }
        [JsonPropertyName("media_mgr_timeouts")] public long media_mgr_timeouts { get; set; }
        [JsonPropertyName("media_prop_timeouts")] public long media_prop_timeouts { get; set; }
        [JsonPropertyName("media_errors")] public long media_errors { get; set; }
        [JsonPropertyName("media_error")]
        [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
        public string? media_error { get; set; }
        [JsonPropertyName("manager_cached")] public bool manager_cached { get; set; }
    }

    public string BuildStatusJson(long since)
    {
        var snap = _latest();
        if (snap == null) return "{\"online\":false}";

        double age = Program.LastCollectAgeSec;

        var view = new StatusView
        {
            online = true,
            ts = snap.ts,
            foreground = snap.foreground,
            fg_source = snap.fg_source,
            apps = snap.apps,
            media = snap.media,
            input_idle_sec = snap.input_idle_sec,
            session_locked = snap.session_locked,
            display_state = snap.display_state,
            manual_lock = snap.manual_lock,
            cursor = _sensor.Cursor,
            // ★ 采集本身的新鲜度：HTTP 活着 ≠ 数据是活的
            app_version = Program.AppVersion,
            check_interval = Program.Cfg.check_interval,
            collect_age_sec = age < 0 ? null : Math.Round(age, 1),
            collect_stalled = Program.CollectStalled,
            collector_recoveries = Program.TotalRecoveries,
            process_restarts = Program.ProcessRestarts,
            media_timeouts = _sensor.MediaTimeouts,
            media_skips = _sensor.MediaSkips,
            media_throttled = _sensor.MediaThrottled,
            media_age_sec = _sensor.MediaAgeSec < 0 ? null : _sensor.MediaAgeSec,
            media_mgr_timeouts = _sensor.MediaMgrTimeouts,
            media_prop_timeouts = _sensor.MediaPropTimeouts,
            media_errors = _sensor.MediaErrors,
            media_error = string.IsNullOrEmpty(_sensor.MediaLastError) ? null : _sensor.MediaLastError,
            manager_cached = _sensor.MediaManagerCached,
        };
        if (since >= 0) view.events = _sensor.EventsSince(since).ToList();

        if (_cfg().compat_legacy_status)
        {
            var legacy = BuildLegacyStatus(snap);
            if (!string.IsNullOrEmpty(legacy)) view.legacy_status = legacy;
        }

        return JsonSerializer.Serialize(view, JsonOpts);
    }

    /// <summary>
    /// 过渡期兼容：把事实拼成旧插件能认的一句话（旧插件会包成「（用户当前状态：X）」）。
    /// 这是**兼容垫片**，不是 v4 的正式路径；插件端升级后可在配置里关掉。
    /// </summary>
    public static string BuildLegacyStatus(Snapshot s)
    {
        if (!string.IsNullOrWhiteSpace(s.manual_lock)) return Clip(s.manual_lock.Trim(), 40);
        if (s.display_state == "off") return "离开中";

        var playing = s.media.FirstOrDefault(m => m.status == "Playing" && !string.IsNullOrWhiteSpace(m.title));
        string fg = "";
        if (s.foreground != null)
        {
            var t = s.foreground.title;
            fg = (string.IsNullOrWhiteSpace(t) || t.Length > 24) ? s.foreground.proc : t;
        }

        if (!string.IsNullOrEmpty(fg) && playing != null) return Clip($"在 {fg}，同时听着 {playing.title}", 60);
        if (!string.IsNullOrEmpty(fg)) return Clip($"在 {fg}", 60);
        if (playing != null) return Clip($"在听 {playing.title}", 60);
        return "";
    }

    private static string Clip(string s, int n) => s.Length <= n ? s : s[..n];

    public void Dispose() => Stop();
}
