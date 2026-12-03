# 设计说明（贡献者视角）

本文件讲**为什么这么写**，不重复 README 的用法。改动前请先读完这一页，尤其是「设计取舍」和「已知限制」。

## 1. 定位与边界

- 这个插件的唯一职责：把**另一台机器的事实状态**翻译成一段可注入的上下文。
- 它不做的事：不截屏、不读文件、不出网（只访问用户配置的内网地址）、不主动发消息、不判断"用户在干什么"（措辞交给 LLM）。
- 采集端（`tools/StatusSender`）只报事实，插件端做全部判断。这条边界是硬约束：改注入规则不需要重装桌面程序。

## 2. 数据流

```
游戏/工作机                       AstrBot 主机
┌──────────────┐   HTTP GET    ┌──────────────────────────┐
│ StatusSender │◄──────────────│ status_monitor 插件       │
│  :5000/status│   每 N 秒      │  轮询 → 状态机 → compose  │
└──────────────┘   (默认 10s)   │  → 注入 on_llm_request    │
                               └──────────────────────────┘
```

1. `poller` 后台任务按 `fetch_interval` 拉一次快照（`core.fetch.fetch_once`：`urllib` + 3 秒超时，跑在线程里避免阻塞事件循环）。
2. 快照写入 `Runtime.state`：`snapshot`、`last_contact`、`seen`（进程出现次数，供页面勾选）。
3. `MonitorState.update` 把快照化成「当前状态 + 起点」（见 §3）。
4. 对话触发 `on_llm_request` → 先判白名单 → `core.compose.compose(consume=True)` → 有内容就拼到 `req.system_prompt`。

代码分层是硬约束：`core/` **不 import astrbot**（CI 有守卫），所以 `tools/test_state_injection.py` 能在不装 AstrBot 的情况下跑真实逻辑；`main.py` 只做装配与生命周期。

## 3. 状态模型：为什么是"当前状态"而不是"事件"

v4 之前是事件队列 + 游标：每条窗口切换都进队列，逐条消费。问题很具体——**关掉的应用还躺在待注入里**，模型会以为你还在用。改成"当前状态"后：

- 只保留**此刻仍生效**的状态，关掉的窗口自动消失（不是被"消费"掉，而是根本不存在了）。
- 每条状态带一个**起点**：`_fg_since` / `_media_since[key]`，值取"插件第一次读到该状态的时刻"，精度 ± 一个拉取间隔。
- 起点只在**身份变化**时重置：媒体用 `应用|歌名` 做指纹，暂停/继续不重置（同一首歌暂停半小时再播，起点仍是第一次听到）。
- 前台身份变了但标题变了（同一浏览器换标签）不重置起点，只更新展示文本。

### 分档（`build_candidates`）

| 档位 | 内容 | 说明 |
| --- | --- | --- |
| 1 | 当前前台应用 | 最近一个"可报的"前台（不在跳过名单） |
| 2 | 媒体-播放中 | |
| 3 | 媒体-暂停 | |
| 4 | 显示器亮起 | 信息量最低 |

`max_events`（默认 3）截断档位；`max_item_chars` / `max_total_chars` 截断文本。

### 短路独占

熄屏、锁定、失联三种状态**不参与抢名额**，直接独占输出一条，避免"熄屏了但还在报游戏"。失联的时间戳钉在**最后一次成功通信**的时刻，所以文案是"5 分钟前关机"而不是"现在关机"。

## 4. 白名单（v4.1.0）

- `whitelist` 为空 = 不限制（保持 v4.0.2 行为）。
- 条目两种写法：QQ 号（按发送者放行其所有会话）、完整会话 UMO（只放行该会话）。
- **精确匹配**，刻意不做子串/前缀：填 `123` 不能放过 `1234`。生态里常见的 `a in b or b in a` 写法在这里是安全事故。
- ★ **必须在 `compose(consume=True)` 之前判定**。`compose(consume=True)` 有副作用：写 `_last_inject_at`、清 `_force_inject`、清一次性标志。先 compose 再判白名单，一个陌生人发条消息就能把"只报一次"的行永久吞掉。

## 5. 去重与心跳

- 内容与上次成功注入**完全相同** → 等 `inject_refresh_min`（默认 30 分钟）再注入一次，作为"我还在"的心跳；设 0 = 永不重复。
- 内容一变立刻注入。
- **插件重启后、失联恢复后**各强制注入一次（`_force_inject`），把断联期间的空白补上。

## 6. 跳过名单

- 关键词命中**标题或进程名**都算跳过。必须同时查进程名：页面勾选提交的是进程名，而 `Taskmgr` 的标题是"任务管理器"，只查标题会勾不掉。
- 语义是"这类窗口不算我的活动"：既不顶替前台行，也不清空它（切 QQ 聊两句，前台行仍然是游戏）。

## 7. 失败与降级

| 情况 | 行为 |
| --- | --- |
| 采集端连不上 | 按 `offline_timeout` 判失联，注入"关机"文案，轮询继续，不刷屏报错 |
| 快照字段缺失 | 各字段都有 `.get()` 兜底，缺字段不抛异常 |
| AstrBot 不支持 `register_web_api` | 打 warning，页面不可用，注入功能不受影响 |
| 配置项类型错误 | 读取处做 `try/int/默认值` 兜底，不用坏值 |
| 页面保存失败 | 返回 `error_response`，不改内存里的配置 |

## 8. 设计取舍

- **为什么不给采集端加判断逻辑**：采集端是 C# 桌面程序，改一次要重新编译分发；插件是 Python，改一行重启即可。所有规则放插件侧，迭代成本低一个数量级。
- **为什么不用事件队列**：见 §3，模型层 bug（"已关闭的应用还在"）无法靠修队列解决，只能换模型。
- **为什么白名单是精确匹配**：隐私闸门，宽松匹配等于没闸门。
- **为什么页面后端只有三个接口**：页面只需要"看现状 / 改跳过名单 / 立即刷新"，其余全部只读。
- **为什么注入用 `system_prompt` 而不是插入对话**：状态是环境信息，不是对话内容，插进消息流会污染上下文和记忆。

## 9. 已知限制

1. **没有持久化**：`seen`、起点、`last_inject_at` 都在内存里，重启即清空，重启后必然重新注入一次。
2. **单采集端**：只支持一个 `game_pc_url`，多机需要改造成列表。
3. **注入条数上限 3**：再多会挤占上下文，且信息价值递减。
4. **时区**：起点用本机 `time.localtime` 展示，跨时区部署会显示错时间。
5. **`main.py` 的薄封装是兼容层**：`_hhmm`、`_app_name`、`_refresh_min` 等旧方法名保留下来给离线测试和外部脚本用，实现都在 `core/`。新增逻辑不要往这层加。

## 10. 扩展点

- 多采集端：把 `game_pc_url` 改成列表，`_snapshot` 变成 dict；`build_candidates` 合并多机结果。
- 新档位：在 `TIER_*` 常量后追加，`build_candidates` 里给候选，`select` 不用改。
- 新页面接口：`_register_web_apis` 里 `register(...)` 一行，处理函数照 `api_overview` 写。

## 11. 结构变更记录

改目录、拆文件、换装配方式，都在这里记一行。没记视为没改。

| 日期 | 版本 | 改动 | 原因 | 影响文件 |
| --- | --- | --- | --- | --- |
| 2026-10-10 | 4.0.0 | 采集端换成 `tools/StatusSender/`，删除 v3 的游标增量协议；新增 `pages/status/` | 事件流水模型会残留已关闭窗口，改报"当前状态" | `tools/StatusSender/*`、`pages/status/*`、`main.py` |
| 2026-10-14 | 4.0.2 | 状态机加"起点"与失联时间戳 | 注入要能说"自 HH:MM 起"，失联文案要说"5 分钟前关机" | `main.py` |
| 2026-11-28 | 4.1.1 | 新增 `docs/`（DESIGN、api）；4 处裸 `except` 改日志；CI 增版本一致性；Release 附单文件 exe | 贡献者无从了解设计；异常静默吞掉难排障；用户装采集端要装 SDK | `docs/DESIGN.md`、`docs/api.md`、`main.py`、`.github/workflows/check.yml`、`README.md` |
| 待办 | — | `core/` 拆分（`fetch`/`state`/`compose`/`whitelist`/`text`） | 现在 819 行单类，按职责分块更规整；**不以行数为硬指标**，随下次功能改动顺带迁，一次迁一个模块 | `main.py` → `core/*`、`tools/test_logic.py`（导入方式） |
| 2026-11-28 | 4.2.0 | 落地 `core/` 分层：`constants`/`text`/`state`/`runtime`/`fetch`/`whitelist`/`compose`/`overview`/`diagnostics`；`main.py` 降为装配层（约 290 行）；`core` 禁止 import astrbot（CI 守卫） | 单类 819 行改一处要通读；判断逻辑与框架耦合导致只能靠假桩测试 | `main.py`、`core/*`（新增）、`tools/test_logic.py`（改按包导入）、`tools/test_state_injection.py`（状态属性改 `p.state.*`）、`.github/workflows/check.yml`、`README.md`、`docs/DESIGN.md` |

| 2026-11-28 | 4.2.0 | 流程收口：repo 改为**唯一编辑源**（旧 `plugin\status_monitor_v4` 源目录与 `repo.seed\` 归档后删除）；新增 `tools/check.ps1`（与 CI 同款五项自检）、`tools/sync.ps1`（线上↔repo 差异核对与回写）；`tools/deploy.ps1` 默认源改为 repo 根、显式文件清单部署 | 同一份代码存三份必然漂移；手工部署易漏文件与 `__pycache__` | `tools/check.ps1`（新增）、`tools/sync.ps1`（新增）、`tools/deploy.ps1`、`docs/DESIGN.md`、`README.md` |
| 2026-11-28 | 4.2.0 | 流程收口：repo 改为**唯一编辑源**（旧 `plugin\status_monitor_v4` 源目录与 `repo.seed\` 归档后删除）；新增 `tools/check.ps1`（与 CI 同款五项自检）、`tools/sync.ps1`（线上↔repo 差异核对与回写）；`tools/deploy.ps1` 默认源改为 repo 根、显式文件清单部署 | 同一份代码存三份必然漂移；手工部署易漏文件与 `__pycache__` | `tools/check.ps1`（新增）、`tools/sync.ps1`（新增）、`tools/deploy.ps1`、`docs/DESIGN.md`、`README.md` |
| 2026-11-28 | 4.2.1 | 运维脚本移出公开仓库：`check.ps1`/`deploy.ps1`/`sync.ps1`/`inject_preview.py` 迁到项目本地 `_运维\`；`tools\` 只保留采集端源码、离线测试、敏感串扫描 | 这些脚本绑定本机目录（AstrBot 安装路径、内部数据根），对使用者无用，还会把私人路径写进公开仓库 | `tools/*`（删 4）、`README.md`、`tools/scan_secrets.py`（本机目录改由环境变量注入） |
| 2026-12-03 | 4.2.2 | 适配 AstrBot 4.30 左侧「扩展功能」入口：`metadata.yaml` 增 `views` 声明（`status`→「状态监控」+ 说明），列表/页面标题不再回落成目录名；删掉 metadata 内失效的 `i18n` 块（4.30 只读 `.astrbot-plugin/i18n/*.json`） | 4.30 的列表标题只认 `views[].title`，旧 `i18n.pages` 不参与；metadata 里的 i18n 不会被加载，留着只会误导维护者 | `metadata.yaml` |

## 12. 仓库工程面待办

记录仓库层面**已知的、还没处理干净的问题**，避免"看起来都好了"。

| 项 | 现状 | 影响 | 计划 |
| --- | --- | --- | --- |
| 线上运行版本落后 | 线上 4.2.2 与仓库一致（2026-12-03 已同步并重载） | — | 已完成 |
| 英文标题 | 列表标题固定取 `views[].title`（中文）；仓库未提供 `.astrbot-plugin/i18n/en-US.json` | 英文界面显示中文标题 | 需要时补真实 i18n 文件，不影响功能 |
| `main.py` 单文件 | ~~约 820 行、37 个方法~~ 4.2.0 已拆为装配层 + `core/`（约 290 行） | — | 已完成 |
| 页面无截图 | 页面随 AstrBot 改版会变样 | 文档缺图 | 不放图（过期比没有更糟），README 给入口路径 |
| 采集端 exe 体积 | 单文件自带运行时 132 MB | 下载慢 | 保留；README 同时给框架依赖的编译命令（约 25 MB，需装 .NET 9 运行时） |
| 默认 `whitelist` 为空 | 安装后默认"谁都能拿到状态" | 新用户可能没意识到 | 4.1.2 页面顶部提示条；README「隐私」写明 |
| 无 Windows 实机自动回归 | CI 只做编译与离线规则测试 | 采集端行为改动无法自动验证 | 采集端自带 `--stalltest` / `--uitest`，改动后手工跑 |
