# 变更记录

格式：`## [版本] - YYYY-MM-DD`，只记对外可见的行为变化。

## [4.2.2] - 2026-12-03

- 适配 AstrBot 4.30.0 左侧「扩展功能」入口标题：`metadata.yaml` 新增 `views` 声明（`status` → 「状态监控」+ 说明），列表与页面标题不再回落成目录名 `status`。
- AstrBot 4.30 的 i18n 只读 `.astrbot-plugin/i18n/<locale>.json`，`metadata.yaml` 内旧写法 `i18n.pages` 已不生效，改为 `i18n.views` 保留英文标题 `Status Monitor`。
- 行为不变：页面仍是 `pages/status/index.html`（4.30 在 `views/status/index.html` 缺失时自动回退），注入逻辑与接口均未改动。

## [4.2.1] - 2026-11-28

- 无行为变化。发布内容为仓库工程面收口：`repo` 成为唯一编辑源（不再有独立源目录与 `repo.seed`）；仓库新增 `tools/scan_secrets.py`（本地与 CI 共用的敏感串规则）与离线测试；部署、同步、自检这类绑定本机目录的运维脚本留在项目本地，不进公开仓库。
- 安全扫描规则收紧：新增本机账户路径、非示例内网 IP 两项检查，CI 与本地用同一份规则，不再出现“本地过、CI 松”的落差。
- 采集端未改动，本版 Release 不重复上传 exe（用 v4.2.0 的下载链接）。

## [4.2.0] - 2026-11-28

- 结构重构：`main.py` 从 819 行单类改为**装配层**，业务逻辑拆进 `core/`（`constants`/`text`/`state`/`runtime`/`fetch`/`whitelist`/`compose`/`overview`/`diagnostics`）。
- `core/` 不依赖 AstrBot，离线测试直接跑真实状态机、组装与白名单逻辑（CI 增加分层守卫，`core/` 出现 `import astrbot` 即失败）。
- 行为与 4.1.2 一致：注入文案、起点、心跳、跳过名单、白名单判定顺序全部未改，属纯结构升级，可平滑替换。
- 离线测试改为**按包导入**插件（与 AstrBot 线上加载方式一致），`tools/test_logic.py` 的逻辑预览与 `tools/test_state_injection.py` 的 18 项断言均通过。
- CI 版本一致性校验改读 `core/constants.py`。

## [4.1.2] - 2026-11-28

- 页面在白名单为空时顶部显示提示条：说明「任何会话都能拿到状态」，并给出填写方法（QQ 号或 `/sid` 的 UMO）。填了名单后提示条自动消失。
- 新增 `CONTRIBUTING.md`、`CODE_OF_CONDUCT.md`、PR 模板，补齐仓库协作文件。
- `.gitignore` 补 .NET 构建产物（`bin/`、`obj/`、`dist/`、`*.user`），避免本地编译后误提交。
- README 补白名单默认开放的风险说明与采集端体积说明。

## [4.1.1] - 2026-11-28

- 新增 `docs/DESIGN.md`（架构与设计取舍）与 `docs/api.md`（采集端快照字段 + 插件 Web API 契约）。
- README 补「故障排查」「卸载」「贡献」三节，覆盖"页面打不开""一直显示关机""白名单不生效"等常见问题。
- 拉取失败、身份字段读取失败、停止轮询失败等异常改为记录日志，不再静默吞掉（仅 debug 级别，不刷屏）。
- CI 增加：`main.py` 的 `PLUGIN_VERSION` 必须与 `metadata.yaml` 的 `version` 一致。
- Release 附带采集端单文件 exe（`StatusSender-v4.0.4-win-x64-selfcontained.exe`，自带运行时，下载即用），README 安装步骤同步更新。

## [4.1.0] - 2026-10-16

- 新增聊天侧白名单 `whitelist`：非空时只有名单内的 QQ 或会话 UMO 能拿到状态注入；留空等于不限制（即 4.0.2 的行为）。
- 白名单判定放在 `compose(consume=True)` 之前，名单外会话的上下文不受影响。
- 配置页补充 `whitelist` 填写说明与 `/sid` 查询提示。

## [4.0.2] - 2026-10-14

- 注入模型从"历史事件流水"改为「当前仍生效的状态 + 起点」，关掉的窗口不再残留在待注入队列里。
- 每行格式改为 `【状态】名称（属性，自 HH:MM 起）`。

## [4.0.0] - 2026-10-10

- 重构为「采集端只报事实、插件端做判断」：采集端输出纯状态快照，注入规则全部收在插件侧。
- 新增 WebUI 页面 `pages/status/`：实时查看状态与起点，勾选跳过窗口（写回 `skip_titles`）。
- 采集端换成 `tools/StatusSender/`（v4），去掉旧的游标增量协议。

## [3.x]

- 早期版本（v3.0.4 及以前）为本地自用迭代，未单独发版。
