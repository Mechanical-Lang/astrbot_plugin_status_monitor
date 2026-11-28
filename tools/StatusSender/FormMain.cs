namespace StatusSender;

public class FormMain : Form
{
    private Label _statusLabel = null!, _subLabel = null!, _mediaLabel = null!, _metaLabel = null!, _lockLabel = null!;
    private TextBox _inputBox = null!;
    private Label _serverLabel = null!;
    private NotifyIcon _tray = null!;
    private DateTime _lastServerInfoUtc = DateTime.MinValue;

    private static readonly Color Bg = Color.FromArgb(0x1E, 0x1E, 0x2E);
    private static readonly Color CardBg = Color.FromArgb(0x31, 0x32, 0x44);
    private static readonly Color Accent = Color.FromArgb(0x89, 0xB4, 0xFA);
    private static readonly Color Green = Color.FromArgb(0xA6, 0xE3, 0xA1);
    private static readonly Color Yellow = Color.FromArgb(0xF9, 0xE2, 0xAF);
    private static readonly Color Red = Color.FromArgb(0xF3, 0x8B, 0xA8);
    private static readonly Color Muted = Color.FromArgb(0x6C, 0x70, 0x86);
    private static readonly Color InputBg = Color.FromArgb(0x45, 0x47, 0x5A);

    public FormMain()
    {
        var cfg = Program.Cfg;

        Text = $"AstrBot 状态发送器 {Program.AppVersion}";
        Icon = Program.GetAppIcon();
        Size = new Size(470, 500);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        BackColor = Bg;
        Font = new Font("Microsoft YaHei UI", 9f);
        FormClosing += (_, e) => { e.Cancel = true; Hide(); };

        int y = 10;

        var title = new Label
        {
            Text = $"🎮  AstrBot 状态发送器 {Program.AppVersion}",
            Font = new Font("Microsoft YaHei UI", 12f, FontStyle.Bold),
            ForeColor = Accent, BackColor = CardBg,
            Size = new Size(446, 40), Location = new Point(7, y),
            TextAlign = ContentAlignment.MiddleCenter,
        };
        Controls.Add(title);
        y += 48;

        // === 当前事实 ===
        var card = new Panel { Size = new Size(446, 120), Location = new Point(7, y), BackColor = CardBg };
        card.Controls.Add(new Label
        {
            Text = "📡 当前前台（事实）", Font = new Font("Microsoft YaHei UI", 8f),
            ForeColor = Muted, BackColor = Color.Transparent, Location = new Point(14, 8), AutoSize = true,
        });
        _statusLabel = new Label
        {
            Text = "等待采集...", Font = new Font("Microsoft YaHei UI", 13f, FontStyle.Bold), ForeColor = Green,
            BackColor = Color.Transparent, Size = new Size(418, 30), Location = new Point(14, 26),
            TextAlign = ContentAlignment.MiddleCenter, AutoEllipsis = true,
        };
        _subLabel = new Label
        {
            Text = "", Font = new Font("Microsoft YaHei UI", 8f), ForeColor = Accent,
            BackColor = Color.Transparent, Size = new Size(418, 20), Location = new Point(14, 58),
            AutoEllipsis = true,
        };
        _mediaLabel = new Label
        {
            Text = "", Font = new Font("Microsoft YaHei UI", 8f), ForeColor = Green,
            BackColor = Color.Transparent, Size = new Size(418, 20), Location = new Point(14, 78),
            AutoEllipsis = true,
        };
        _metaLabel = new Label
        {
            Text = "", Font = new Font("Microsoft YaHei UI", 7.5f), ForeColor = Muted,
            BackColor = Color.Transparent, Location = new Point(14, 98), AutoSize = true,
        };
        _lockLabel = new Label
        {
            Text = "", Font = new Font("Microsoft YaHei UI", 7.5f), ForeColor = Yellow,
            BackColor = Color.Transparent, Location = new Point(200, 98), AutoSize = true,
        };
        card.Controls.Add(_statusLabel); card.Controls.Add(_subLabel);
        card.Controls.Add(_mediaLabel); card.Controls.Add(_metaLabel); card.Controls.Add(_lockLabel);
        Controls.Add(card);
        y += 126;

        // === 手动锁定 ===
        var lockP = new Panel { Size = new Size(446, 72), Location = new Point(7, y), BackColor = CardBg };
        lockP.Controls.Add(new Label
        {
            Text = "✏️ 手动锁定（作为事实上报，由 AstrBot 端决定怎么用）", Font = new Font("Microsoft YaHei UI", 8f),
            ForeColor = Muted, BackColor = Color.Transparent, Location = new Point(14, 6), AutoSize = true,
        });
        _inputBox = new TextBox
        {
            Font = new Font("Microsoft YaHei UI", 10f), Size = new Size(240, 28), Location = new Point(14, 28),
            BackColor = InputBg, ForeColor = Color.White, BorderStyle = BorderStyle.None,
        };
        var setBtn = new Button
        {
            Text = "锁定", Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Bold), Size = new Size(80, 28),
            Location = new Point(262, 28), BackColor = Accent, ForeColor = Bg, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
        };
        setBtn.FlatAppearance.BorderSize = 0;
        setBtn.Click += (_, _) =>
        {
            var t = _inputBox.Text.Trim();
            if (string.IsNullOrEmpty(t)) return;
            Program.ManualLockStatus = t;
            _inputBox.Clear();
            _lockLabel.Text = "🔒 已锁定";
        };
        var clearBtn = new Button
        {
            Text = "清除", Font = new Font("Microsoft YaHei UI", 8f), Size = new Size(80, 28),
            Location = new Point(350, 28), BackColor = Red, ForeColor = Bg, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
        };
        clearBtn.FlatAppearance.BorderSize = 0;
        clearBtn.Click += (_, _) => { Program.ManualLockStatus = ""; _lockLabel.Text = ""; };
        _inputBox.KeyDown += (_, e) => { if (e.KeyCode == Keys.Enter) setBtn.PerformClick(); };
        lockP.Controls.Add(_inputBox); lockP.Controls.Add(setBtn); lockP.Controls.Add(clearBtn);
        Controls.Add(lockP);
        y += 78;

        // === 服务信息 ===
        var infoP = new Panel { Size = new Size(446, 108), Location = new Point(7, y), BackColor = CardBg };
        infoP.Controls.Add(new Label
        {
            Text = "🌐 服务信息", Font = new Font("Microsoft YaHei UI", 8f),
            ForeColor = Muted, BackColor = Color.Transparent, Location = new Point(14, 6), AutoSize = true,
        });
        _serverLabel = new Label
        {
            Font = new Font("Consolas", 9f), ForeColor = Accent, BackColor = Color.Transparent,
            Location = new Point(14, 24), AutoSize = true,
        };
        infoP.Controls.Add(_serverLabel);
        Controls.Add(infoP);
        y += 114;

        // === 底部按钮 ===
        var settingsBtn = new Button
        {
            Text = "⚙️ 设置", Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Bold),
            Size = new Size(120, 30), Location = new Point(14, y + 2),
            BackColor = CardBg, ForeColor = Accent, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
        };
        settingsBtn.FlatAppearance.BorderSize = 0;
        settingsBtn.Click += (_, _) => new SettingsForm().ShowDialog(this);
        Controls.Add(settingsBtn);

        Controls.Add(new Label
        {
            Text = "配置文件: 同目录 config.json", Font = new Font("Microsoft YaHei UI", 7f), ForeColor = Muted,
            BackColor = Color.Transparent, Location = new Point(160, y + 10), AutoSize = true,
        });

        // === 托盘 ===
        _tray = new NotifyIcon
        {
            Text = $"AstrBot 状态发送器 {Program.AppVersion}",
            Visible = true,
            Icon = Program.GetAppIcon(),
        };
        var menu = new ContextMenuStrip();
        menu.Items.Add("显示窗口", null, (_, _) => { Show(); Activate(); });
        menu.Items.Add("设置", null, (_, _) => new SettingsForm().ShowDialog());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("退出", null, (_, _) => { _tray.Visible = false; Environment.Exit(0); });
        _tray.ContextMenuStrip = menu;
        _tray.DoubleClick += (_, _) => { Show(); Activate(); };

        UpdateServerInfo();
    }

    protected override void SetVisibleCore(bool value)
    {
        if (!IsHandleCreated && Program.Cfg.start_minimized)
        {
            CreateHandle();
            value = false;
        }
        base.SetVisibleCore(value);
    }

    // ---------------------------------------------------------------- 刷新界面
    /// <summary>
    /// 由采集循环（线程池线程）调用。**一律 BeginInvoke，绝不用同步 Invoke**：
    /// 同步 Invoke 会等 UI 线程处理完才返回，UI 线程一旦不泵消息，采集线程就被一起拖死
    /// （v4.0.1 的隐患）。句柄还没建好就直接跳过这一帧，UI 少刷一次没关系。
    /// </summary>
    public void UpdateFromSnapshot(Snapshot s)
    {
        if (IsDisposed || Disposing) return;
        if (!IsHandleCreated) return;
        if (InvokeRequired) { try { BeginInvoke(() => UpdateFromSnapshot(s)); } catch { } return; }

        if (!string.IsNullOrEmpty(s.manual_lock))
        {
            _statusLabel.Text = s.manual_lock;
            _statusLabel.ForeColor = Accent;
        }
        else if (s.foreground != null)
        {
            string win = s.foreground.window ?? "windowed";
            string badge = win switch { "fullscreen" => "  [全屏]", "maximized" => "  [最大化]", _ => "" };
            _statusLabel.Text = $"{s.foreground.proc}{badge}";
            _statusLabel.ForeColor = win == "windowed" ? Green : Yellow;
        }
        else
        {
            _statusLabel.Text = "(无前台窗口)";
            _statusLabel.ForeColor = Muted;
        }

        double age = Program.LastCollectAgeSec;
        bool stalled = Program.CollectStalled;
        if (stalled)
        {
            _subLabel.ForeColor = Red;
            _subLabel.Text = $"⚠️ 采集卡死 {age:F0}s，正在自愈（第 {Program.TotalRecoveries} 次）"
                             + (string.IsNullOrEmpty(s.foreground?.title) ? "" : $" · 最后标题: {s.foreground!.title}");
        }
        else
        {
            _subLabel.ForeColor = Accent;
            _subLabel.Text = $"{s.foreground?.title ?? ""}";
        }

        var playing = s.media.Where(m => m.status == "Playing" && !string.IsNullOrWhiteSpace(m.title)).ToList();
        var paused = s.media.Where(m => m.status != "Playing" && !string.IsNullOrWhiteSpace(m.title)).ToList();
        var parts = new List<string>();
        foreach (var m in playing.Take(2)) parts.Add($"▶ {m.title}{(string.IsNullOrEmpty(m.artist) ? "" : " / " + m.artist)}");
        foreach (var m in paused.Take(2)) parts.Add($"⏸ {m.title}");
        _mediaLabel.Text = parts.Count > 0 ? "媒体: " + string.Join("   ", parts) : "媒体: (无)";

        string disp = s.display_state switch { "on" => "亮", "off" => "灭", "dimmed" => "变暗", _ => "未知" };
        string ageTxt = age < 0 ? "—" : $"{age:F0}s 前";
        _metaLabel.Text = $"应用 {s.apps.Count} 个 · 空闲 {s.input_idle_sec}s · 显示器 {disp} · 事件 #{Program.Sensor.Cursor} · 请求 {Program.Http?.ServedRequests ?? 0} · 采集 {ageTxt}";
        _metaLabel.ForeColor = stalled ? Red : Muted;

        // 服务信息面板（含自愈统计）每 5 秒刷一次就够，别每帧都去查本机 IP
        if ((DateTime.UtcNow - _lastServerInfoUtc).TotalSeconds > 5)
        {
            _lastServerInfoUtc = DateTime.UtcNow;
            UpdateServerInfo();
        }
    }

    public void UpdateServerInfo()
    {
        if (IsDisposed || Disposing) return;
        if (!IsHandleCreated) return;
        if (InvokeRequired) { try { BeginInvoke(UpdateServerInfo); } catch { } return; }

        string ips;
        try { ips = string.Join(", ", Program.GetLocalIPs()); } catch { ips = "?"; }
        var running = Program.Http?.Running == true ? "运行中" : "未启动";
        double age = Program.LastCollectAgeSec;
        string health = age < 0 ? "还没采到第一份"
            : Program.CollectStalled ? $"⚠️ 采集卡死 {age:F0}s"
            : $"采集正常（{age:F0}s 前）";
        _serverLabel.Text =
            $"本机 IP: {ips}\n" +
            $"端口: {Program.Cfg.server_port}  ({running})\n" +
            $"状态地址: http://{(ips.Split(',').FirstOrDefault() ?? "?").Trim()}:{Program.Cfg.server_port}/status\n" +
            $"{health}  自愈 {Program.TotalRecoveries} 次  媒体超时 {Program.Sensor.MediaTimeouts} 次\n" +
            $"(v4 不需要管理员权限)";
    }

    /// <summary>看门狗/自愈动作的托盘气泡提示（线程安全，失败就忽略，不影响自愈本身）。</summary>
    public void Notify(string title, string text)
    {
        if (IsDisposed || Disposing || !IsHandleCreated) return;
        try
        {
            BeginInvoke(() =>
            {
                try
                {
                    _tray.BalloonTipTitle = title;
                    _tray.BalloonTipText = text;
                    _tray.ShowBalloonTip(5000);
                }
                catch { }
            });
        }
        catch { }
    }

    /// <summary>重启自身前先把托盘图标收掉，免得留下一个点不动的幽灵图标。</summary>
    public void HideTray()
    {
        if (IsDisposed || Disposing || !IsHandleCreated) return;
        try { BeginInvoke(() => { try { _tray.Visible = false; } catch { } }); } catch { }
    }
}
