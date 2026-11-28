# 接口契约

两段接口：**采集端 HTTP（插件消费）** 与 **插件 Web API（页面消费）**。字段以 `main.py` 实际读取为准，本文只列会被读取的字段，多出来的字段一律透传或忽略。

## 1. 采集端：`GET /status`

默认地址 `http://<采集端>:5000/status`，由插件按 `fetch_interval` 轮询。超时 3 秒，非 200 或非法 JSON 视为一次失败（不立即判失联，按 `offline_timeout` 累计）。

```json
{
  "ts": 1761234567,
  "display_state": "on",          // on | off
  "manual_lock": "",              // 非空 = 用户手动锁定，字符串即文案
  "input_idle_sec": 12,
  "foreground": {
    "proc": "GameX.exe",
    "title": "GameX",
    "window": "fullscreen",       // fullscreen | maximized | windowed
    "fullscreen": true            // 兼容旧版：window 缺失时用它推断
  },
  "apps": [
    { "proc": "chrome.exe", "title": "文档 - Microsoft Edge", "window": "maximized" }
  ],
  "media": [
    {
      "app": "cloudmusic.exe",
      "title": "鸳鸯债",
      "artist": "SC",             // 可缺
      "status": "Playing"         // Playing | Paused
    }
  ]
}
```

### 可选的新鲜度字段（插件只透传给页面）

`app_version`、`check_interval`、`collect_age_sec`、`collect_stalled`、`media_age_sec`、`media_timeouts`、`media_mgr_timeouts`、`media_prop_timeouts`、`media_error`、`manager_cached`、`collector_recoveries`、`process_restarts`。

作用：页面能区分"在线但数据是死的"（`collect_age_sec` 持续变大、`collect_stalled=true`）。缺字段不影响注入。

### 契约要点

- **只报事实**：不要在这里算时长、起点、优先级，插件端算。
- **`ts` 是采集时刻**：插件用它在冷启动时给起点兜底。
- **必须稳定**：字段名与枚举值不要改，改了要同步插件端。

## 2. 插件 Web API

注册在 `/<插件名>/...` 下，即 `/astrbot_plugin_status_monitor/...`。依赖 `Context.register_web_api`（AstrBot 4.29+ 可用；不支持时插件打 warning，注入功能不受影响）。

### `GET /astrbot_plugin_status_monitor/overview`

返回页面所需的全部状态，只读。

| 字段 | 说明 |
| --- | --- |
| `version` | 插件版本 |
| `config` | 页面展示用的配置快照（`whitelist` 不在此处，见 `whitelist` 顶层字段） |
| `online` / `offline` | 最近 60 秒内有通信 / 已超 `offline_timeout` |
| `last_contact_age` | 距最后一次成功通信的秒数 |
| `fg_state` | 当前前台：`proc`、`title`、`window`、`since`（时间戳）、`since_hhmm`、`held_sec` |
| `media_state` | 每条媒体：`key`（`应用|歌名` 指纹）、`since`、`since_hhmm`、`held_sec` |
| `last_inject_age` / `force_next` | 距上次注入秒数 / 下次是否强制注入 |
| `foreground`、`apps`、`media`、`display_state`、`input_idle_sec`、`manual_lock` | 采集端原始事实 |
| `game` | 采集端新鲜度字段透传（见上） |
| `seen` | 见过的进程列表（按出现次数倒序），页面勾选跳过名单用 |
| `skip` | 当前跳过名单 |
| `whitelist` | 当前白名单（空 = 不限制） |
| `last_access` | 最近一次访问判定：`at`、`allowed`、`reason`、`umo`、`sender_id`、`platform_id` |
| `preview` | `compose(consume=False)` 的结果，即"现在注入会是什么样" |
| `candidates` | 当前候选：`tier`、`since`、`hhmm`、`text` |

### `POST /astrbot_plugin_status_monitor/skip`

请求体 `{"skip": ["关键词1", "关键词2"]}`。写入配置并尝试持久化。

- 非数组 → `{"error": "skip 必须是数组"}`。
- 保存失败 → `error_response`，内存配置不回滚以外的副作用没有。
- 成功 → `{"saved": true, "skip": [...]}`。

### `POST /astrbot_plugin_status_monitor/refresh`

立即拉一次采集端，返回与 `overview` 相同的结构。

- `game_pc_url` 为空 → `{"error": "game_pc_url 为空"}`。
- 拉取异常 → `{"error": "拉取失败: ..."}`。

## 3. 聊天侧入口

| 入口 | 作用 |
| --- | --- |
| `/sid`（AstrBot 内置） | 查自己的 `unified_msg_origin`，填白名单用 |
| `/statustest` | 插件自带自测：打印当前快照、候选、这轮会注入什么 |

## 4. 兼容性

- 插件 `astrbot_version: ">=4.5.0"`；实测 4.29.4 可用。
- 采集端 `net9.0-windows10.0.19041.0`，即 Windows 10 19041+ / Windows 11。
