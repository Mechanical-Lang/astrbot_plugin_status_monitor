# 贡献指南

一个 AstrBot 插件 + 一个 Windows 采集端。改动前先读 `docs/DESIGN.md`（为什么这么写）和 `docs/api.md`（接口契约）。

## 环境

- Python 3.10+，AstrBot 4.29+（插件本体无第三方依赖，只用标准库）
- 编译采集端需要 .NET 9 SDK（`dotnet --list-sdks` 能看到 9.x）
- 平台：Windows 10 19041+ / Windows 11（采集端依赖 WinRT）

## 改动前先跑测试

```bash
python tools/test_state_injection.py   # 状态机 / 白名单 / 心跳 / 强制注入（断言版）
python tools/test_logic.py             # 候选选择与文本裁剪（打印版，需要采集端可选）
```

两个都能离线跑；`test_logic.py` 传地址时会去打真实采集端，不传就用内置样例。

## 提 PR 的硬要求

1. **不碰行为边界**。采集端只报事实、插件端做判断；不要往采集端塞判断逻辑。
2. **白名单判定必须在 `compose(consume=True)` 之前**。`consume=True` 会写 `_last_inject_at`、清 `_force_inject`，先 compose 再判名单等于给陌生人一个吞消息的按钮。
3. **白名单精确匹配**。不要改成子串/前缀匹配（`123` 不能放过 `1234`）。
4. **新可选项进 `_conf_schema.json`**，必须有 `default`，默认值保持改动前的行为。
5. **只做一件事**。一个 PR 一个问题；结构改动单独提，并在 `docs/DESIGN.md` §11 记一行。
6. **不留隐私**。提交前自查：真实 IP、QQ 号、绝对路径、密钥、日志里的个人信息，一律用示例值（`192.168.1.10`、`100000000`）。

## 提交信息

`类型: 说明`，类型用 `feat` / `fix` / `docs` / `chore` / `refactor`。行为变化同步写进 `CHANGELOG.md`。

## 报 bug

走 Issue 的「Bug 报告」表单，带上插件版本、AstrBot 版本、采集端版本、`/statustest` 输出和相关日志。没有这些的 issue 大概率只能靠猜。
