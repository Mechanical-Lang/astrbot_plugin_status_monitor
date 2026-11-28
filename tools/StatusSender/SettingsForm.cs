using System.Text.Json;

namespace StatusSender;

/// <summary>
/// v4 设置：**规则表已移除**（v4 只报事实，判断在 AstrBot 插件端）。
/// v4.0.4 起：<b>config.json 里的每一个可调项都能在这里改</b>（两列排布，一屏放下）。
/// </summary>
public class SettingsForm : Form
{
    private NumericUpDown _port = null!, _interval = null!, _mediaPoll = null!, _mediaTimeout = null!;
    private NumericUpDown _stallSoft = null!, _stallRestart = null!;
    private CheckBox _autoStart = null!, _minimized = null!, _compat = null!, _watchdog = null!;
    private Label _status = null!;

    private static readonly Color Bg = Color.FromArgb(0x1E, 0x1E, 0x2E);
    private static readonly Color CardBg = Color.FromArgb(0x31, 0x32, 0x44);
    private static readonly Color Accent = Color.FromArgb(0x89, 0xB4, 0xFA);
    private static readonly Color Green = Color.FromArgb(0xA6, 0xE3, 0xA1);
    private static readonly Color Yellow = Color.FromArgb(0xF9, 0xE2, 0xAF);
    private static readonly Color Red = Color.FromArgb(0xF3, 0x8B, 0xA8);
    private static readonly Color Muted = Color.FromArgb(0x6C, 0x70, 0x86);
    private static readonly Color InputBg = Color.FromArgb(0x45, 0x47, 0x5A);

    public SettingsForm()
    {
        Text = $"⚙️ 设置 {Program.AppVersion}";
        Icon = Program.GetAppIcon();
        Size = new Size(480, 520);
        StartPosition = FormStartPosition.CenterParent;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false; MinimizeBox = false;
        BackColor = Bg;
        Font = new Font("Microsoft YaHei UI", 9f);

        const int x1 = 20;
        const int x2 = 250;
        int y = 14;

        Label Cap(string t, int x, int yy) => new()
        {
            Text = t, ForeColor = Muted, BackColor = Color.Transparent,
            Location = new Point(x, yy), AutoSize = true,
        };
        NumericUpDown Num(int val, int min, int max, int x, int yy, int w = 130) => new()
        {
            Minimum = min, Maximum = max, Value = Math.Clamp(val, min, max),
            Font = new Font("Consolas", 10f), Size = new Size(w, 26),
            Location = new Point(x, yy), BackColor = InputBg, ForeColor = Color.White,
            BorderStyle = BorderStyle.FixedSingle,
        };

        // ---- 第 1 行：服务 / 采集 ----
        Controls.Add(Cap("HTTP 服务端口（改完立即生效）", x1, y));
        _port = Num(Program.Cfg.server_port, 1024, 65535, x1, y + 20);
        Controls.Add(_port);
        Controls.Add(Cap("采集间隔（秒）", x2, y));
        _interval = Num(Program.Cfg.check_interval, 1, 60, x2, y + 20);
        Controls.Add(_interval);
        y += 62;

        // ---- 第 2 行：媒体 ----
        Controls.Add(Cap("媒体查询间隔（秒，最小 5）", x1, y));
        _mediaPoll = Num(Program.Cfg.media_poll_sec, 5, 600, x1, y + 20);
        Controls.Add(_mediaPoll);
        Controls.Add(Cap("媒体单项超时（毫秒）", x2, y));
        _mediaTimeout = Num(Program.Cfg.media_timeout_ms, 200, 20000, x2, y + 20);
        Controls.Add(_mediaTimeout);
        y += 62;

        // ---- 第 3 行：自愈 ----
        Controls.Add(Cap("卡死判定（秒，最小 10）", x1, y));
        _stallSoft = Num(Program.Cfg.stall_soft_sec, 10, 600, x1, y + 20);
        Controls.Add(_stallSoft);
        Controls.Add(Cap("连续重建 N 次后重启进程", x2, y));
        _stallRestart = Num(Program.Cfg.stall_restart_after, 1, 20, x2, y + 20, 90);
        Controls.Add(_stallRestart);
        y += 62;

        // ---- 开关（两列）----
        CheckBox Chk(string t, bool v, int x, int yy) => new()
        {
            Text = t, Checked = v, ForeColor = Color.White, BackColor = Color.Transparent,
            Location = new Point(x, yy), AutoSize = true,
        };
        _autoStart = Chk("开机自动启动（无需管理员）", Program.GetAutoStart(), x1, y);
        _minimized = Chk("启动后最小化到托盘", Program.Cfg.start_minimized, x2, y);
        Controls.Add(_autoStart); Controls.Add(_minimized);
        y += 28;
        _compat = Chk("输出兼容字段 status", Program.Cfg.compat_legacy_status, x1, y);
        _watchdog = Chk("采集看门狗（自动自愈）", Program.Cfg.watchdog_enable, x2, y);
        Controls.Add(_compat); Controls.Add(_watchdog);
        y += 34;

        // ---- 说明 ----
        Controls.Add(new Label
        {
            Text = "v4 只上报事实（前台/标题/全屏/空闲/媒体/应用列表），由 AstrBot 插件端判断「在做什么」。\n" +
                   "媒体查询间隔是防止把媒体接口问死（v4.0.4）；看门狗负责卡死自愈。",
            ForeColor = Muted, BackColor = Color.Transparent,
            Location = new Point(x1, y), Size = new Size(430, 40),
        });
        y += 46;

        _status = new Label
        {
            Text = "", ForeColor = Green, BackColor = Color.Transparent,
            Location = new Point(x1, y), Size = new Size(430, 52),
        };
        Controls.Add(_status);
        y += 58;

        // ---- 按钮 ----
        var saveBtn = new Button
        {
            Text = "保存并立即生效", Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Bold),
            Size = new Size(160, 34), Location = new Point(x1, y),
            BackColor = Accent, ForeColor = Bg, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
        };
        saveBtn.FlatAppearance.BorderSize = 0;
        saveBtn.Click += (_, _) => Save();

        var cancelBtn = new Button
        {
            Text = "关闭", Size = new Size(90, 34), Location = new Point(x1 + 176, y),
            BackColor = CardBg, ForeColor = Red, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
        };
        cancelBtn.FlatAppearance.BorderSize = 0;
        cancelBtn.Click += (_, _) => Close();

        var defaultsBtn = new Button
        {
            Text = "恢复默认", Size = new Size(100, 34), Location = new Point(x1 + 280, y),
            BackColor = CardBg, ForeColor = Yellow, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
        };
        defaultsBtn.FlatAppearance.BorderSize = 0;
        defaultsBtn.Click += (_, _) => ApplyDefaults();

        Controls.Add(saveBtn);
        Controls.Add(cancelBtn);
        Controls.Add(defaultsBtn);
    }

    /// <summary>把界面上的值灌回默认（不落盘，等用户点保存）。</summary>
    private void ApplyDefaults()
    {
        var d = AppConfig.CreateDefault();
        _port.Value = d.server_port;
        _interval.Value = d.check_interval;
        _mediaPoll.Value = d.media_poll_sec;
        _mediaTimeout.Value = d.media_timeout_ms;
        _stallSoft.Value = d.stall_soft_sec;
        _stallRestart.Value = d.stall_restart_after;
        _minimized.Checked = d.start_minimized;
        _compat.Checked = d.compat_legacy_status;
        _watchdog.Checked = d.watchdog_enable;
        _status.ForeColor = Yellow;
        _status.Text = "已恢复为默认值，点「保存并立即生效」才写入 config.json";
    }

    private void Save()
    {
        Program.Cfg.server_port = (int)_port.Value;
        Program.Cfg.check_interval = (int)_interval.Value;
        Program.Cfg.media_poll_sec = (int)_mediaPoll.Value;
        Program.Cfg.media_timeout_ms = (int)_mediaTimeout.Value;
        Program.Cfg.stall_soft_sec = (int)_stallSoft.Value;
        Program.Cfg.stall_restart_after = (int)_stallRestart.Value;
        Program.Cfg.start_minimized = _minimized.Checked;
        Program.Cfg.compat_legacy_status = _compat.Checked;
        Program.Cfg.watchdog_enable = _watchdog.Checked;

        string autoMsg = "";
        if (_autoStart.Checked != Program.GetAutoStart())
        {
            Program.SetAutoStart(_autoStart.Checked, out autoMsg);
            Program.Cfg.auto_start = _autoStart.Checked;
        }

        try
        {
            var path = Program.ResolveConfigPath();
            File.WriteAllText(path, JsonSerializer.Serialize(Program.Cfg,
                new JsonSerializerOptions { WriteIndented = true, Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping }));
        }
        catch (Exception ex)
        {
            _status.ForeColor = Red;
            _status.Text = "保存失败: " + ex.Message;
            return;
        }

        Program.ReloadConfig();

        // 自启动状态（读回来的真实值，不是勾选框）
        var reg = Program.GetAutoStartRaw();
        var lines = new List<string>
        {
            Program.Http?.Running == true
                ? $"已保存 ✓  服务运行中（端口 {Program.Cfg.server_port}）"
                : $"已保存，但端口 {Program.Cfg.server_port} 未监听成功",
            $"配置文件: {Program.ResolveConfigPath()}",
            reg.Length > 0 ? $"自启(注册表 Run): {reg}" : "自启: 未启用",
        };
        if (Program.HasLegacyTask())
            lines.Add($"⚠️ 旧版计划任务 {Program.LegacyTaskNamePublic} 仍在（需管理员清理）");

        _status.ForeColor = string.IsNullOrEmpty(autoMsg) && !Program.HasLegacyTask() ? Green : Yellow;
        _status.Text = string.Join("\n", lines);
        if (!string.IsNullOrEmpty(autoMsg))
            MessageBox.Show(autoMsg, "开机自启动", MessageBoxButtons.OK,
                Program.HasLegacyTask() ? MessageBoxIcon.Warning : MessageBoxIcon.Information);
    }
}
