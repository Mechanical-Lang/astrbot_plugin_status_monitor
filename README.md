# 状态监控 · astrbot_plugin_status_monitor

把**另一台电脑（游戏机）的事实状态**——前台窗口、全屏与否、正在播放的媒体、开机/关机——作为上下文注入 AstrBot 的对话里。模型不用猜"你在干嘛"，它读到的是事实。

```
【状态】GameX（全屏，自 00:50 起）
【状态】汽水音乐：鸳鸯债 - SC（播放中，自 00:55 起）
```

一句话原则：**采集端只报事实，插件端做判断**。采集端不解释、不推断，所有"这条要不要注入、注入多少字"的决定都在插件侧完成，改规则不用重装桌面程序。

## 组成

| 部分 | 位置 | 说明 |
| --- | --- | --- |
| 插件 | 仓库根 + `core/` | 装进 AstrBot 的插件本体。`main.py` 只做装配（注册、轮询、注入挂钩），判断逻辑全在 `core/` |
| 采集端 | `tools/StatusSender/` | Windows 桌面小程序（C#），轮询本机窗口并对外提供一个 HTTP 快照接口 |
| 辅助脚本 | `tools/` | 采集端源码、离线测试、敏感串扫描（部署等本机运维脚本不进公开仓库） |

### 代码结构

```
main.py            装配层：注册生命周期/命令/钩子/页面 API，起后台轮询
core/              业务内核（不 import astrbot，可离线单测）
  constants.py       插件名、版本、档位、默认值
  text.py            标题清洗、截断、时间显示、跳过名单解析
  state.py           状态机：快照 → 当前状态 + 起点（含失联/亮屏）
  runtime.py         配置读取 + 状态持有（core 的唯一入口对象）
  fetch.py           采集端 HTTP 拉取
  whitelist.py       白名单解析与精确匹配
  compose.py         候选 → 名额 → 去重/心跳 → 注入文本
  overview.py        页面 /overview 的 JSON 视图
  diagnostics.py     /statustest 的诊断文本
pages/status/      WebUI 页面（AstrBot 自动扫描）
tools/             采集端源码 + 离线测试 + 敏感串扫描（与 CI 共用规则）
```

改注入规则只动 `core/compose.py`；改字段解析只动 `core/text.py`；`main.py` 里不应该出现业务判断。

## 安装

**AstrBot 插件管理里直接填仓库地址安装**，或手动放进 `AstrBot/data/plugins/`：

```bash
cd AstrBot/data/plugins
git clone https://github.com/Mechanical-Lang/astrbot_plugin_status_monitor.git
```

装好后在插件配置页填 `game_pc_url`（采集端的 HTTP 地址），默认 `http://192.168.1.10:5000/status`。

## 运行前提

1. **采集端要先跑起来**。两种装法：
   - **下载即用**：到 [Releases](https://github.com/Mechanical-Lang/astrbot_plugin_status_monitor/releases) 下载 `StatusSender-v4.0.4-win-x64-selfcontained.exe`（单文件，自带 .NET 运行时，**不用装 SDK**），双击运行，托盘出现图标即开始监听。该 exe 挂在 `v4.2.0`（采集端未随插件版本重发），v4.2.1/v4.2.2 的 Release 只有插件代码。
   - **自己编译**：完整源码就在本仓库 `tools/StatusSender/`（含它自己的 README、设置界面截图、`--stalltest` 自愈演练开关），不需要额外仓库。`dotnet build -c Release` 得到框架依赖版（约 25 MB，运行需装 .NET 9 桌面运行时）；要单文件自带运行时就用 `dotnet publish -r win-x64 --self-contained -p:PublishSingleFile=true`（约 132 MB）。用 Visual Studio 打开 `StatusSender_v4.csproj` 也可以。

   > 体积说明：Release 那个 132 MB 是"下载即用"的代价（打包了运行时）。机器上已有 .NET 9 的话，自己编 25 MB 的框架依赖版更省。

   采集端是 .NET 9 桌面程序（目标框架 `net9.0-windows10.0.19041.0`，**Windows 10 19041+ / Windows 11**），运行后监听一个本地端口并输出 JSON 快照。插件不发请求给公网，只访问你配的内网地址。
2. **两台机器在同一内网**（同一路由器/同一网段），防火墙放行采集端端口。跨公网需要自己加隧道，本仓库不做这件事。
3. AstrBot `>= 4.5.0`。
4. 插件本身**无第三方 Python 依赖**（只用标准库 + AstrBot API）。

> 版本说明：插件版本由 `metadata.yaml` 决定（当前 4.2.2）；采集端是独立程序，自带版本号（当前 4.0.4），两者可以分开升级，不必强行对齐。

采集端连不上时插件不会报错刷屏，会按 `offline_timeout` 判定失联并注入一条"关机"文案（时间戳钉在最后一次成功通信的时刻，所以说的是"5 分钟前关机"而不是"现在关机"）。

## 界面

采集端设置窗口（`tools/StatusSender`，v4.0.4 实物截图，布局未变）：

![设置窗口](tools/StatusSender/screenshots/settings_v4.0.4.png)

> 插件的 WebUI 页面在 AstrBot 侧栏，截图会随界面改版过期，这里不放图；打开插件页即可看到实时状态。


## 配置项

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `game_pc_url` | `http://192.168.1.10:5000/status` | 采集端快照地址 |
| `whitelist` | `[]` | 聊天白名单。填 QQ 号=这个人的所有会话都放行；填完整会话 UMO（如 `my_bot:FriendMessage:100000000`）=只放行该会话。**留空=不限制**。名单外的人照常聊天，只是不带你的状态 |
| `fetch_interval` | `10` | 后台拉取间隔（秒） |
| `inject_refresh_min` | `30` | 与上次完全相同的内容，隔多久重新注入一次；`0`=只有内容变化才注入 |
| `max_events` | `3` | 每轮最多注入几条 |
| `max_item_chars` | `80` | 单条截断字数 |
| `max_total_chars` | `200` | 整段截断字数 |
| `offline_timeout` | `30` | 多久无响应算失联（秒） |
| `offline_status` | `关机` | 失联文案 |
| `skip_titles` | 任务切换/系统托盘溢出… | 窗口标题命中关键词则不注入（可在页面里勾选维护） |

现成示例见 `config.example.json`（示例值已中性化，直接改成你自己的地址即可）。

## WebUI 页面

插件自带 `pages/status/`，AstrBot 会自动扫描，在侧栏出现"状态监控"页：实时看当前状态与起点，勾选要跳过的窗口标题（写回 `skip_titles`）。

## 注入规则要点

- 注入的是**此刻还在生效的状态 + 起点**，不是历史事件流水——关掉的窗口不会留在上下文里。
- 插件重启后、采集端失联恢复后，各强制注入一次，不受 `inject_refresh_min` 限制。
- 判定在白名单之后、`compose` 之前，所以名单外会话的上下文完全不受影响。

## 故障排查

**插件页打不开 / 侧栏没有"状态监控"**

先看 AstrBot 日志有没有 `当前 AstrBot 不支持 register_web_api`。有这行说明 AstrBot 版本太老（需 4.29+），页面不可用但注入功能仍然正常。

**一直显示"关机"，但采集端在跑**

按顺序排：

1. 在 AstrBot 那台机器上直接访问 `http://<采集端IP>:5000/status`，能出 JSON 才说明网络通。
2. 出不来 → 防火墙/不同网段/采集端端口被占。采集端正运行时端口被占会启动失败，看它自己的日志。
3. 能出 JSON 但页面还是离线 → 检查 `game_pc_url` 是不是写成了 `localhost`（插件跑在 AstrBot 主机上，`localhost` 指向 AstrBot 自己，不是游戏机）。
4. 地址对了仍不通 → 点页面"立即刷新"看返回的报错文本，会带具体异常。

**状态里出现不该出现的窗口**

页面勾选对应进程 → 保存，写回 `skip_titles`。关键词同时匹配**标题和进程名**；直接填进程名（如 `Taskmgr.exe`）最稳。

**白名单填了但没生效**

- 空表 = 不限制，这不是故障。
- 填 QQ 号是按**发送者**放行，不是按会话。
- 填会话要填完整 UMO，用 `/sid` 取，形如 `my_bot:FriendMessage:100000000`。
- 精确匹配，`123` 不会放过 `1234`；改完配置要重载插件。

**注入的条数/字数不对**

`max_events` 控条数，`max_item_chars` / `max_total_chars` 控长度。改了不生效先确认改的是插件配置页而不是 `config.example.json`。

**同一句话反复出现**

内容不变时按 `inject_refresh_min` 的心跳重复（默认 30 分钟）。不想重复就设成 `0`。

**想确认这轮到底注入了什么**

聊天里发 `/statustest`，会打印当前快照、候选列表和本轮注入文本，不需要真的对话。

## 卸载

1. AstrBot 插件管理里停用/删除 `astrbot_plugin_status_monitor`（手动装的就删 `data/plugins/` 下对应目录）。
2. 采集端单独退出，取消它的开机自启（设置窗口里关）。
3. 删掉插件配置（`data/config/` 下对应项）即可，仓库不留任何数据。

## 贡献

`docs/DESIGN.md` 讲架构与取舍，`docs/api.md` 讲接口契约。改注入规则前请先读 DESIGN §4（白名单的判定顺序有副作用约束）。

```
python tools/test_state_injection.py   # 状态机与注入逻辑的离线测试
python tools/test_logic.py             # 候选选择与文本裁剪
```

CI 在 Windows 上还会编译采集端（`dotnet build tools/StatusSender`），改 C# 代码请确保能过。

## 隐私

- 采集端只上报窗口标题、进程名、媒体标题这类**本机可见信息**，不上传文件、不截屏、不记录键盘。
- 状态只注入到你白名单里的会话。想彻底关掉：停用插件即可，采集端也可以单独退出。
- **默认 `whitelist` 为空 = 不限制**，也就是机器人所在的任何会话都能拿到状态。自己部署时建议第一件事就填上白名单（QQ 号或 `/sid` 取到的 UMO）；`/statustest` 的诊断内容同样受这份名单约束，名单外只回身份提示。
- 仓库内不含任何真实地址、QQ 号或密钥。

## AI 辅助说明

本项目的代码、文档与发布流程**由 AI 辅助完成**，作者负责需求定义、设计取舍、实机验证与发版决定。具体范围：

- 插件代码（含 v4 起的注入逻辑与 4.2.0 的 `core/` 分层重构）：AI 起草，作者审读、离线测试与线上实测后才发版。
- 文档（README、`docs/DESIGN.md`、`docs/api.md`、CHANGELOG）：AI 起草，结论以作者验收为准。
- 采集端 `tools/StatusSender/`：在同一流程中维护，改动需在 Windows 实机跑 `--uitest` / `--stalltest` 才认可。
- 导出脱敏与 Git Data API 发布脚本：AI 编写，每次发版都校验远端 SHA 与本地提交一致。

这样标注的原因：让使用者知道**维护方式**——issue/PR 按普通开源项目对待即可，也可以直接描述现象让 AI 复现；引用本项目时按 MIT 署名。

## 许可

MIT，见 `LICENSE`。
