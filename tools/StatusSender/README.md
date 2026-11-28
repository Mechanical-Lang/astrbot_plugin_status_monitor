# StatusSender v4.0.4 —— 游戏端成品

> 取代 v3.0.1（旧版可回退，不随仓库发布）。
> 核心变化：**去掉规则表，只报事实**；判断"在做什么"交给 AstrBot 插件端。
> 窗口样子见 `screenshots/`（`--uitest` 会自动生成）。
>
> **v4.0.2（2026-10-13）**：加入**采集看门狗与自愈**、媒体采集超时退避、窗口标题超时取法、
> 以及 `/status` 的新鲜度字段（`collect_age_sec` / `collect_stalled`）。
> 起因是一次真实事故：采集循环卡死后 HTTP 仍正常应答、快照却永久冻结，插件端连续 5 小时收不到任何事件
> ——复盘、加固清单与实测见本文件 **§8**。
>
> **v4.0.3（2026-10-14）**：修**媒体读不到**。根因是老代码**每次采集都重新申请一次媒体会话管理器**
> （3 秒一次、一天近三万次），把媒体接口打死后再也不返回 —— 这既是老版永久卡死的元凶，
> 也是后来"歌名/视频名一直拿不到"的原因。改法：**管理器取一次长期复用** + **每一步单独限时**，
> 并新增 **`GET /mediadiag`** 自检接口（远程就能看出卡在哪一步）。见 §8.8。
>
> **v4.0.4（2026-10-14）**：**媒体查询节流**（默认 60 秒一次，中间复用上次结果，可配）
> + **设置窗口收纳全部配置项**（含"恢复默认"按钮，两列一屏）。见 §8.9。

---

## 1. 从 v3.0.1 保留了什么 / 改了什么 / 去掉了什么

| | 内容 |
|---|---|
| ✅ **保留** | 主窗口（当前状态展示）、**托盘图标**（显示窗口/设置/退出）、设置窗口、**开机自启**（注册表 HKCU Run）、**启动最小化到托盘**、手动锁定、同目录 `config.json`、Catppuccin 暗色主题、关闭→托盘 |
| 🔄 **改变** | 采集内容改为**事实**：前台进程/标题/全屏、应用列表、媒体会话、输入空闲、显示器状态、**事件流（带游标）**；开机自启用普通权限（不再 `/rl HIGHEST`） |
| ❌ **去掉** | **规则表**（`rules` / `priority` / `match_exact` / 每规则文案）、`idle_timeout` / `idle_status`、`astrbot_url` / `user_id`（从未使用）、**管理员权限要求** |

### 关键改进：不再需要管理员

v3 用 `HttpListener` 绑 `http://*:5000/`，**必须**管理员或 `netsh http add urlacl`，否则弹"权限错误"。
v4 改用 **`TcpListener`** 自己实现极简 HTTP → 普通用户直接可跑，`app.manifest` 也从
`requireAdministrator` 改成 `asInvoker`（实测非管理员绑定成功）。

---

## 2. 配置（`config.json`，同 exe 目录；见 `config.example.json`）

| 字段 | 默认 | 说明 |
|---|---|---|
| `server_port` | 5000 | HTTP 端口（改完立即生效） |
| `check_interval` | 3 | **采集间隔**（秒）。建议 2~3，慢了会漏掉短暂的窗口切换 |
| `auto_start` | false | 开机自启（写任务计划 `AstrBotStatusSender`） |
| `start_minimized` | false | 启动后直接进托盘 |
| `compat_legacy_status` | **true** | 过渡期兼容：额外输出旧版字段 `status`（一句话），让尚未升级的 v3.0.4 插件继续工作。插件端升级后可关掉 |
| `watchdog_enable` | **true** | 采集看门狗：卡死后自动重建采集循环、必要时重启自身（v4.0.2） |
| `stall_soft_sec` | 30 | 多少秒没有**成功采集**就算卡死（最小 10，v4.0.2） |
| `stall_restart_after` | 3 | 连续软恢复多少次仍没恢复 → 重启自身进程（v4.0.2） |
| `media_timeout_ms` | 2000 | 媒体采集**每一步**的超时（v4.0.3：管理器只取一次并缓存，所以这个值主要管"第一步申请"和"读某个会话标题"）。超时当"没有媒体"并退避 60 秒 |
| `media_poll_sec` | 60 | **媒体会话查询间隔（秒，v4.0.4）**。两次查询之间**复用上次结果**（不能返回空，否则插件端会以为歌"消失又出现"、每分钟重报）。想更实时可调小，最小 5 |

> **v4.0.4 起，以上每一项都能在设置窗口里改**（设置 → 两列排布，含「恢复默认」按钮），
> 不用再手工编辑 `config.json`。

> ⚠️ **迁移提示**：v3 的 `config.json` 里有 `rules` 等字段，v4 会忽略它们，
> 但 `check_interval` 会被沿用（v3 通常是 10）。**建议把 v4 放到一个新目录**，
> 让它生成干净的默认配置（间隔 3 秒）。

---

## 3. 接口

```
GET /status                    当前快照
GET /status?since=<cursor>     额外返回 id > cursor 的事件（增量，不丢事件）
```

```json
{
  "online": true,
  "ts": 1791746595,
  "fg_source": "foreground",
  "foreground": { "proc": "GenshinImpact", "title": "原神", "fullscreen": true },
  "apps": [ { "proc": "GenshinImpact", "title": "原神", "foreground": true, "z_index": 0 } ],
  "media": [ { "app": "汽水音乐", "title": "九万字 DJ", "artist": "DJ白鸽", "status": "Playing", "position_sec": 0, "duration_sec": 301 } ],
  "input_idle_sec": 6,
  "session_locked": false,
  "display_state": "on",
  "manual_lock": "",
  "events_since_cursor": [
    { "id": 6, "ts": 1791745823, "kind": "app_start", "proc": "Probably Stolen", "title": "Probably Stolen", "fullscreen": true },
    { "id": 7, "ts": 1791745900, "kind": "app_start", "proc": "cloudmusic", "title": "网易云音乐", "fullscreen": false }
  ],
  "cursor": 7,
  "status": "在 msedge，同时听着 九万字 DJ"
}
```

### 三个语义约定（重要）

| 字段/事件 | 约定 |
|---|---|
| **`fullscreen`（挂在事件上）** | **唯一用途：判断"这是不是一个游戏"**。切换那一刻窗口全屏 → 插件注入「**开始玩 X**」；否则 → 「**启动 X**」。**不带游戏名单**，也**不装到每个应用上** |
| **`manual_lock`** | **最高优先级**。非空时插件应忽略所有采样事件，只呈现锁定文案。设锁/解锁各产出一条事件 `lock_set` / `lock_clear` |
| **`status`** | 仅为兼容旧插件的**拼接垫片**，插件升级后可关（配置 `compat_legacy_status=false`） |

- `kind`：`app_start`（前台切换）/ `display_on` / `display_off`（熄屏亮屏）/ `lock_set` / `lock_clear`
- **不报任何"时长"字段**（时长由插件端自己从 0 开始计）

### 新鲜度/自愈字段（v4.0.2 新增，插件端可选读）

**"HTTP 有响应" ≠ "数据是活的"**。所以每一份响应都额外带这几个字段：

| 字段 | 含义 |
|---|---|
| `collect_age_sec` | 距最近一次**成功采集**过了多少秒。持续变大 = 采集出问题了 |
| `collect_stalled` | `collect_age_sec` 是否已超过 `stall_soft_sec`（游戏端自己判的） |
| `collector_recoveries` | 累计"重建采集循环"次数 |
| `process_restarts` | 累计"决定重启自身进程"次数 |
| `media_timeouts` / `media_skips` | 媒体采集超时次数 / 因超时退避而跳过的次数 |
| `media_age_sec` | **当前这份媒体信息是几秒前采的**（v4.0.4 节流期间会变大） |
| `media_throttled` | 因为"媒体查询间隔"节流而跳过的次数（v4.0.4） |
| `media_mgr_timeouts` / `media_prop_timeouts` / `media_errors` | **哪一步坏**：申请管理器超时 / 读某个会话标题超时 / 采集异常（v4.0.3） |
| `manager_cached` | 会话管理器是否已缓存（v4.0.3：缓存后不再反复申请） |
| `media_error` | 最后一次媒体错误原文，远程判断用（v4.0.3） |
| `app_version` / `check_interval` | 版本号 / 采集间隔，方便远程核对 |

### 媒体自检接口（v4.0.3）

```
GET /mediadiag      逐步体检媒体接口，每一步都限时，返回 JSON（30 秒内复用结果）
```

它按顺序报告：取管理器是否成功（缓存/新申请、耗时）→ 在**专用 STA 线程**里另试一次申请 →
会话数量 → 每个会话的应用名、播放状态、标题/歌手（各自耗时、是否超时），最后给一句 `verdict`：

| verdict | 含义 | 该做什么 |
|---|---|---|
| ✅ 接口正常，0 个会话 | 没人在放东西 | 不是故障 |
| ✅ 媒体接口正常，标题也读得到 | 好了 | — |
| ⚠️ 能拿到会话但标题读不出 | 某个播放器的会话卡住 | 关掉那个播放器（或重启它） |
| ❌ 连管理器都拿不到 | 媒体接口本身坏了 | **重启这台电脑** |

> 插件端建议：`collect_age_sec` 持续 > 3×`fetch_interval`（或 `collect_stalled=true`）时，
> 按"游戏端数据冻结"处理（等同失联），别再当成在线正常。
> 只加字段不改旧字段，未升级的 v4.0.0/v4.0.1 插件不受影响。

---

## 4. 部署 / 从 v3 迁移

```powershell
# 1) 关掉可能残留的旧实例：托盘图标 → 右键 → 退出   （否则 5000 端口被占用）

# 2) 拷到固定目录（放好之后再设自启，因为自启记的是完整路径）
#    ★ 游戏电脑上的**实际部署目录**是 D:\StatusSender\（本文档早期写的 D:\StatusSender\ 是旧信息）
#      config.json 与 status_sender.log 都生成在 **exe 所在的那个目录**里
copy .\...\tools\StatusSender\dist\StatusSender.exe D:\StatusSender\

# 3) 设开机自启（命令行即可，不用开 GUI）—— 一定要在**新目录**里执行，否则自启还指着旧 exe
D:\StatusSender\StatusSender.exe --autostart on
D:\StatusSender\StatusSender.exe --autostart status     # 核对：Run 值必须指向这个新路径

# 4) 清理 v3.0.1 留下的计划任务（需要**管理员**，只需做一次）
schtasks /delete /tn "AstrBotStatusSender" /f

# 5) 启动
D:\StatusSender\StatusSender.exe
```

- 首次运行会在同目录生成 `config.json`
- 主窗口「🌐 服务信息」会显示 `状态地址`，AstrBot 端填这个

### ★ 开机自启：v4.0.1 换成注册表方式

v4.0.0 用的是计划任务（`schtasks`），**实际会失效**：

> v3.0.1 建的任务带 `/rl HIGHEST`（最高权限）。v4 以**普通用户**去 `schtasks /create /f`
> 覆盖它会被系统拒绝，而旧代码 `catch { }` **把错误静默吞掉了** ——
> 结果旧任务一直留着，开机拉起的是旧程序（或旧路径已不存在→什么都不启动）。

v4.0.1 改成 **`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`**：

| | 计划任务（旧） | 注册表 Run（新） |
|---|---|---|
| 需要管理员 | 创建/覆盖时可能被拒 | **不需要** |
| 状态可见性 | 任务计划里，容易有残留 | 一个值，`--autostart status` 一看就明白 |
| 启动会话 | ONLOGON | 登录后在用户会话，托盘图标正常 |
| 失败表现 | 静默失败（catch 吞掉） | 写失败会在设置窗口弹框说明 |

- 注册的值形如：`"D:\StatusSender\StatusSender.exe" --startup`
- **`--startup`** 让程序以托盘方式启动，不弹主窗口
- 启用时程序会**顺带尝试删除**旧计划任务；如果删不掉（权限不足），设置窗口会明确提示需要管理员执行哪条命令

---

## 5. 诊断（无界面模式）

```powershell
StatusSender.exe --autostart status      # 自启注册了什么 + 旧任务是否残留
StatusSender.exe --autostart on|off      # 命令行开关自启
StatusSender.exe --selftest out.json     # 采集一次写文件（含事件与兼容 status）
StatusSender.exe --serve 5096            # 无界面启动 HTTP，用于联调（/status 与 /mediadiag）
StatusSender.exe --uitest                # 只构造窗口不显示；顺带写出两张窗口截图
StatusSender.exe --stalltest 5095 1 99   # ★ 自愈演练：故意让采集卡死，看看门狗能不能救回来
StatusSender.exe --stalltest 5095 3 2    #    全量演练：软恢复 2 次后真重启自身进程
```

日志：同目录 `status_sender.log`（>512KB 轮转为 `.log.1`）。自愈动作、采集异常都会写进去。

---

## 6. 验证状态（2026-10-12）

### 6.1 接口体检（对线上实机跑过）

| 检查项 | 结果 |
|---|---|
| 字段完整性（字段名/类型/无多余字段） | ✅ 无任何"时长"类残留 |
| 不带 `since` 时省略 `events_since_cursor` | ✅ 符合设计 |
| 游标单调性 + 零重复投递（连续 5 次轮询） | ✅ |
| 响应耗时 | ✅ 1–3 ms（首次含建连 54 ms） |
| 并发 8 路请求 | ✅ 8/8 返回 200 |
| 异常输入 `since=-1` / `999999` / `abc` | ✅ 均合理返回（无效值等价于不带） |
| 未知路径 / 根路径 | ✅ 404 / 200 |
| 多播放器媒体列表 | ✅ 实测 3 条会话同时上报 |

### 6.2 体检发现并修复的 2 个 bug（★ 重要）

**都是"启动瞬间的假事件"**，实测证据：

```
[1] 16:24:54  app_start   "D:\StatusSender - 文件资源管理器"   ← 假事件
[2] 16:24:54  display_on                                               ← 假事件
```

| bug | 原因 | 修法 |
|---|---|---|
| 启动时把"当时恰好在前台的窗口"报成"启动" | 首次采样时 `_activeProc` 为空 → 触发一次 `app_start` | 首次采样只**记录**当前前台（`_seeded` 标志），不产出事件 |
| 启动时凭空报一次"亮屏" | 注册电源通知会送来一个初始值，被当成变化 | 仅在**两个已知状态之间**发生真实变化时才产出事件（`unknown → x` 只记录） |

修复后实测：全新启动、第一次采样产出 **0 条事件** ✅

### 6.3 其它验证

| 项 | 结果 |
|---|---|
| 编译 | ✅ 0 警告 0 错误 |
| **非管理员绑定** | ✅ 实测通过（`TcpListener` 方案） |
| UI 构造（`--uitest`） | ✅ 主窗口与设置窗口构造无异常 |
| **游戏电脑实机运行** | ✅ 端口 5000 正常服务，主窗口/设置窗口/托盘正常打开 |
| **无边框全屏 `fullscreen`** | ✅ 实测 `Probably Stolen` 全屏时 `fullscreen=true` |
| **迁移零破坏** | ✅ 换 v4 后旧插件仍通过 `status` 字段继续注入，日志无错误 |
| 开机自启 / 手动锁定事件 | ⏳ 待实机点一遍确认 |

---

## 7. 与旧版源码的关系

- 旧版源码（v3.0.1）**保留**，作为回滚参考；确认 v4 稳定后可移入 `legacy/`
- 早期采集逻辑原型的能力已全部并入本程序
- 构建要求：**.NET 9 SDK**，`net9.0-windows10.0.19041.0`（媒体会话需要 WinRT 投影）

构建命令（与线上 exe 形态一致：单文件、框架依赖、24.5 MB）：

```powershell
dotnet publish StatusSender_v4.csproj -c Release -r win-x64 --self-contained false `
  -p:PublishSingleFile=true -p:DebugType=none -o <输出目录>
```

---

## 8. v4.0.2：采集看门狗与自愈（2026-10-13 事故复盘）

### 8.1 事故现象

AstrBot 插件端（`status_monitor v4.0.0`）**连续约 5 小时完全不注入**，但：

- 游戏端 `http://192.168.1.10:5000/status` 正常返回 200，`online: true`
- 插件端日志显示它每 10 秒拉一次、`last_contact_age` 只有几秒 —— 拉取一直是成功的

### 8.2 实测证据（当时采集的）

| 观测 | 值 | 说明 |
|---|---|---|
| 直连 `/status` 连续 10 次（跨 90 秒） | `ts` 恒为 `1791865448`（=12:24:08）、`cursor` 恒为 19、apps/idle 逐字节相同 | **采集循环已经不再产出快照** |
| 插件端 overview | `online=true, cursor=19, pending=0, preview=""` | 插件"无新事实可注入"，按设计静默 |
| 插件端 `seen` 计数 | `Plain Craft Launcher 2 = 3548`（≈2×1774 次轮询 ≈ 4 小时 55 分） | 冻结时长与 12:24:08 完全吻合 |

时间线：`11:59:31` 关机 → `12:10:41` 开机 → `12:24:08` **PCL2/Minecraft 上台的同一秒采集卡死** →
此后快照永久冻结；`15:47` 插件把队列里那条 12:00 的陈旧"失联"注入出去并清空了队列
（`compose()` 的失联短路会 `_pending.clear()`），12:10–12:24 那批事件一起被丢掉。

### 8.3 根因

`StartCollector()` 里 `Latest = snap;` 在 `await Sensor.CollectAsync()` **之后**，而旧版**没有任何超时**：
`CollectAsync()` 一旦不返回（最可能是 WinRT 媒体会话 `RequestAsync/GetSessions/TryGetMediaPropertiesAsync`
永不完成；其次是 `GetWindowText/GetWindowTextLength` 对不响应消息的窗口死等），
整个采集就永久停摆 —— HTTP 线程还活着，所以外部看起来"在线"。

**一次卡死 = 永久卡死**，这是 v4.0.1 最要命的缺陷。

### 8.4 加固清单（v4.0.2）

| # | 位置 | 改动 |
|---|---|---|
| 1 | `Program.cs` | **采集看门狗**（独立后台线程，每 2 秒检查）：超过 `stall_soft_sec` 没有成功采集 → 记日志 + **重建采集循环**（代次号让卡死的那一代再也无法发布旧数据）；连续 `stall_restart_after` 次 → **放开端口、拉起自身新实例、本进程退出** |
| 2 | `Sensor.cs` | 媒体采集 **2 秒超时 + 超时后退避 60 秒**：WinRT 不返回就当"没有媒体"，不再拖死主链路（也不再每次采集都堆积一个挂在半路的任务） |
| 3 | `Sensor.cs` | 窗口标题改 **`SendMessageTimeoutW(WM_GETTEXT, SMTO_ABORTIFHUNG, 250ms)`**，彻底不用会死等的 `GetWindowText*` |
| 4 | `FormMain.cs` | UI 更新 `Invoke` → **`BeginInvoke`** + 句柄检查：UI 线程再忙也不会把采集线程拖死；界面显示"采集卡死 N 秒/自愈中"，自愈时弹托盘气泡 |
| 5 | `HttpService.cs` | `/status` 增加新鲜度字段（见 §3）；端口绑定**重试 5 次**（重启自身时旧进程刚放开端口，实测需要重试） |
| 6 | `Program.cs` | `catch { }` 静默重试 → 记一行到 `status_sender.log`；新增 `--stalltest` 自愈演练 |

### 8.5 演练与实测（2026-10-13 本机，v4.0.2 产物）

| 检查项 | 结果 |
|---|---|
| 编译 | ✅ 0 警告 0 错误（.NET 9 SDK） |
| `--selftest` | ✅ 标题读取正常（explorer / DeepSeek Harness / Clash 等跨进程标题都拿到） |
| `--serve 5097` | ✅ `ts` 每次前进、事件流正常、新字段齐全（`collect_age_sec≈2`、`collect_stalled=false`） |
| **`--stalltest 5096 1 99`** | ✅ 采集卡死 10 秒 → 看门狗自动重建 → `ts` 恢复前进、`collector_recoveries=1` |
| **`--stalltest 5095 3 2`** | ✅ 软恢复 2 次 → 拉起新实例（`↻ 已拉起新实例 pid=…`）→ 新实例日志出现 `端口 5095 第 2 次尝试绑定成功` → 采集恢复正常 |
| `--uitest` / `--autostart status` | ✅ 正常 |
| 产物形态 | ✅ 单文件 24.5 MB、框架依赖（与 v4.0.1 的 24.4 MB 同形态，游戏电脑现有 .NET 9 桌面运行时可直接跑） |

### 8.6 部署 / 回滚

```powershell
# 游戏电脑：托盘 → 退出（或在 PowerShell 里 taskkill /f /im StatusSender.exe）
# 部署目录以 exe 实际所在目录为准（线上是 D:\StatusSender\）
copy /Y StatusSender.exe D:\StatusSender\StatusSender.exe
D:\StatusSender\StatusSender.exe       # 重新启动（自启注册项不受影响）

# 回滚：把 dist\StatusSender.v4.0.1.bak.exe 复制回同一个文件名，重启即可
```

部署后自查（10 秒内）：`curl.exe http://127.0.0.1:5000/status` 连续两次，`ts` 必须每次都在变；
`collect_age_sec` 应 <3 且 `collect_stalled=false`。

### 8.7 仍未做 / 建议

- **插件端也要认"数据冻结"**：现在插件只按"HTTP 拉取成功"算在线。建议加：
  `collect_age_sec` 持续 > 3×`fetch_interval` 或 `collect_stalled=true` → 当失联处理；
  另外失联短路注入时应保留 ts **晚于**该失联事件的事件，并在恢复通信后作废队列里的旧失联事件
  （本次事故正是"陈旧失联事件清空了新事件队列"）。本次只改了游戏端。

  > **用户决定（2026-10-14）：这条先不做**，出问题再考虑。思路已记进插件端 README §8 末尾
  > （含"看时间戳有没有前进" 与 "两端时间相减" 两种做法的取舍）。
- 早期采集原型与本程序互不影响。

### 8.8 v4.0.3：媒体"读不到"的根因与修法（2026-10-14）

**现象**：`/status` 里 `media` 永远是空的，`media_timeouts` 约每分钟 +1（6 小时 363 次、退避跳过 6719 次），
"在听什么歌"完全拿不到；把 `media_timeout_ms` 从 2000 提到 5000 也没用 → 说明**不是慢，是不返回**。

**根因**：v4.0.2 及以前，`CollectMediaAsync()` **每一轮采集都调一次
`GlobalSystemMediaTransportControlsSessionManager.RequestAsync()`**。采集间隔 3 秒 →
一天近三万次申请。GSMTC 的官方用法是"申请一次、长期复用"，这样高频申请会把媒体接口打死，
之后所有调用都不再返回 —— 这同时也是 v4.0.1"采集循环永久卡死"的元凶
（当时没有超时，第一次不返回就永久停摆）。

**修法（v4.0.3）**：

| # | 改动 | 解决的问题 |
|---|---|---|
| 1 | **管理器取一次就缓存**（`_mediaMgr`），之后每轮只调 `GetSessions()` | 从"一天三万次申请"变成"一次"，不再把接口打死 |
| 2 | **每一步各自限时**：申请管理器 / 读某会话标题 / 读时间轴 分开卡表 | 某个播放器的会话卡住时，其余会话照报（只报"应用 + 播放状态"），不再整张列表丢光 |
| 3 | **`GET /mediadiag` 自检**（30 秒缓存）：逐步限时 + STA 线程对照 + 每个会话细节 + 一句结论 | 下次再坏，**不用在那台机器上敲命令**，远程读一次就知道卡在哪一步 |
| 4 | `/status` 增加 `media_mgr_timeouts` / `media_prop_timeouts` / `media_errors` / `media_error` / `manager_cached` | 一眼区分"接口坏了"和"只是没在放" |

**本机验证**：编译 0 警告 0 错误；`--stalltest` 自愈演练仍通过；`/mediadiag` 输出
`✅ 接口正常，但当前没有任何程序在播放（0 个会话）`、日志出现 `🎵 媒体会话管理器已取得并缓存`。

**部署后怎么确认**：拷贝新 exe → 重启 → 放一首歌 → 远程读 `GET http://<游戏电脑>:5000/mediadiag`，
`verdict` 为"标题也读得到"且 `/status` 的 `media` 里有歌名即为修好。

### 8.9 v4.0.4：媒体查询节流 + 设置窗口收纳全部配置（2026-10-14）

**做这两件事的原因**：

1. 用户判断"这是访问频率把接口问死了"，要求**媒体会话每分钟查一次**。
   除 v4.0.3 的"管理器只申请一次"外，再加一道闸：**会话查询本身**最多 `media_poll_sec`（默认 60）秒一次，
   两次之间复用上次结果。一天从约 28800 次降到 1440 次。
   ⚠️ **关键细节**：节流期间必须**返回上次结果而不是空**——返回空会让插件端认为歌"消失又出现"
   （它的媒体去重是"从快照里消失就忘掉，再出现会重新报"），变成每分钟重报一次。
2. 用户要求"可设置选项都加到设置里面"：设置窗口改成**两列一屏**，收齐全部 10 项
   （端口、采集间隔、媒体查询间隔、媒体超时、卡死判定、连续重建次数、四个开关），
   并加「恢复默认」按钮。窗口样子见 `screenshots/settings_v4.0.4.png`。

**本机验证**：

| 检查项 | 结果 |
|---|---|
| 编译 | ✅ 0 警告 0 错误 |
| 节流生效 | ✅ 连续三次采样（间隔 10 秒）：`media_age_sec` 4→14→24 秒递增，`media_throttled` 1→4→7 递增，`media_timeouts` 保持 0（说明这 60 秒里**没有再访问媒体接口**） |
| `/mediadiag` | ✅ 新增 `media_poll_sec` 与 `fresh_sample`（诊断会**绕过节流强制刷新一次**，否则看到的可能是缓存） |
| 自愈未回归 | ✅ `--stalltest` 演练通过（自愈 1 次，年龄回到 0.8 秒） |
| UI | ✅ `--uitest` 自动生成两张窗口截图（`screenshots/`），两列布局无重叠、数值正确 |
| 待线上确认 | ⏳ 部署后：`/status` 的 `media` 应持续显示同一首歌、`media_age_sec` 在 0~60 秒之间循环，且插件端不会每分钟重报媒体 |
