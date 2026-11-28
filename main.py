"""Status Monitor v4.1.1 — 「当前状态 + 起点」注入 + 聊天侧白名单 + WebUI 可视化页面

v4.1.0 新增（2026-10-16）：**聊天侧白名单**

* `whitelist` 非空 → 只有命中名单的会话/人才会拿到状态注入；为空 = 不限制（保持 v4.0.2 行为）。
* 名单条目两种写法：**QQ 号**（按发送者，任意会话都放行）或**完整会话 UMO**（只放行那一个会话）。
  用内置 `/sid` 查自己的 UMO（如 `my_bot:FriendMessage:100000000`）。
* 匹配是**精确匹配**（QQ 比 `get_sender_id()`，UMO 比 `unified_msg_origin`），
  **刻意不做子串/前缀匹配** —— 隐私闸门填 `123` 不该放过 `1234`。
* ★★ **判定必须放在 `compose(consume=True)` 之前**：`compose(consume=True)` 会消费状态
  （写 `_last_inject_at`、清 `_force_inject`、清"熄屏/失联/锁定"的一次性标志）。
  先 compose 再判白名单，陌生人一条消息就能把只报一次的行永久吞掉。
* 与之无关的两个"白名单"别混淆：核心的 `platform_settings.id_whitelist` 是**全局精确匹配**
  （命中就把整个事件 `stop_event()`，机器人对该会话对所有插件都变哑巴）；
  核心的会话级插件启停（`SessionPluginManager`）**挡不住** `on_llm_request`。都必须插件自己判。

定稿（2026-10-14）：

* **游戏端只报事实**（前台/媒体/显示器/锁定 + 事实发生的时间戳），不做判断、**不报时长/起点**。
* 插件端注入的是「**当前还在生效的状态 + 起点**」，最多 3 行，档位：
  ① 前台（最近一个"可报的"前台应用）＞ ② 媒体-播放中 ＞ ③ 媒体-暂停 ＞ ④ 显示器亮起。
  → 对话发生在 01:20，状态就是「游戏（全屏，自 00:50 起）」这种形态。
* **起点 = 插件第一次读到该状态的时刻**（精度 ± 一个拉取间隔）。
* **跳过名单 = "这类窗口不算我的活动"**：既不顶替前台行、也不清空它
  （所以切 QQ 聊两句，前台行仍然是游戏 —— "上班玩手机要说在上班"）。
* **去重 = 可配的「注入刷新时间」**（`inject_refresh_min`）：
  与上次成功注入完全相同 → 默认等 30 分钟再注入一次（心跳）；**设 0 = 永不重复**；内容一变立刻注入。
* **重启后 / 失联恢复后强制注入一次**（内容相同也注入，把断联的空白补上）。
* 熄屏 / 锁定 / 失联 → **短路独占**，只报那一条。
* **不再有事件队列与游标**：历史流水已废除 ——
  "已关闭的应用还留在待注入里"正是那个模型的 bug（用户 2026-10-14 认定）。
* 不写"开始玩/在看"：只报「时间 + 名称 + 窗口状态」，措辞交给 LLM。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.request

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, register
from astrbot.api.web import error_response, json_response, request

PLUGIN_NAME = "astrbot_plugin_status_monitor"
PLUGIN_VERSION = "4.1.1"

# 候选分档（数字越小越优先）
#   · 熄屏 / 失联 / 锁定 → **不参与抢名额**，走短路独占（见 compose）
#   · 亮屏 = "电脑在用"，信息量最低 → 放最后
TIER_APP = 1              # 当前前台状态
TIER_MEDIA_PLAYING = 2    # 正在播放
TIER_MEDIA_PAUSED = 3     # 暂停的媒体
TIER_DISPLAY_ON = 4       # 显示器亮起（最低）

# 窗口标题里的噪音（默认值，用户可在页面/配置里改）
DEFAULT_SKIP = ["任务切换", "系统托盘溢出窗口。", "的跳转列表", "Program Manager"]

# 标题短于这个长度就直接当"名字"用（例如游戏名），否则用「进程名：标题」
SHORT_TITLE_LEN = 20
LONG_TITLE_KEEP = 40

# 「注入刷新时间」默认值（分钟）：相同内容隔多久重新注入一次；0 = 永不重复
DEFAULT_REFRESH_MIN = 30


@register(
    PLUGIN_NAME,
    "Mechanical_Lang",
    "从游戏电脑获取事实状态并注入对话；带 WebUI 可视化页面，可勾选跳过哪些窗口。",
    PLUGIN_VERSION,
)
class StatusMonitorPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self._cfg = config

        # ---- 运行状态 ----
        self._snapshot: dict | None = None   # 最近一次快照（游戏端原始事实）
        self._seen: dict[str, dict] = {}     # proc -> {title, last_ts, count}（页面勾选跳过用）
        self._last_contact = 0.0             # 最后一次成功通信

        # ---- 当前状态 + 起点（v4.0.2 的核心）----
        self._fg_proc = ""                   # 当前"可报的"前台进程（跳过名单里的不参与）
        self._fg_title = ""                  # 它的标题（内容，变了会更新文本，但不重置起点）
        self._fg_window = "windowed"
        self._fg_since = 0.0                 # 起点（unix 秒）
        self._media_since: dict[str, int] = {}   # "app|歌名" -> 起点（不含播放状态：暂停/继续不重置）
        self._display_state = ""             # 上一次看到的显示器状态（用来识别 off→on）
        self._display_on_pending = 0         # 待报的"显示器亮起"（只在没有可报前台时用）
        self._display_off_reported = False
        self._announced_lock = ""

        # ---- 失联 ----
        self._offline_since = 0.0            # >0 表示处于失联（值是最后一次成功通信的时刻）
        self._offline_reported = False

        # ---- 注入去重 ----
        self._last_inject_text = ""
        self._last_inject_at = 0.0
        self._force_inject = True            # 启动后第一次必注入；失联恢复/亮屏也会置位

        # ---- 白名单（v4.1.0）----
        self._last_access: dict = {}          # 最近一次"谁被放行/被挡"（诊断用）

        self._poller: asyncio.Task | None = None
        self._register_web_apis()

        logger.info(
            f"[StatusMonitor] v{PLUGIN_VERSION} loaded — url={self._cfg.get('game_pc_url','')}, "
            f"fetch={self._cfg.get('fetch_interval', 10)}s, "
            f"refresh={self._refresh_min()}min, "
            f"whitelist={len(self._whitelist()) or '空(不限制)'}"
        )
        self._start_poller()

    # ==================================================================
    # 后台拉取（v4.0.2：不再带游标 —— 只关心"现在是什么"）
    # ==================================================================
    def _start_poller(self):
        if self._poller is not None and not self._poller.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._poller = loop.create_task(self._poller_main())
            logger.info("[StatusMonitor] poller scheduled")
        except RuntimeError:
            logger.info("[StatusMonitor] poller deferred (no running loop yet)")

    @filter.on_astrbot_loaded()
    async def _on_loaded(self):
        """兜底：__init__ 时事件循环可能还没就绪（该钩子调用时不传参数）。"""
        self._start_poller()

    async def _poller_main(self):
        await asyncio.sleep(1.5)
        try:
            while True:
                url = str(self._cfg.get("game_pc_url", "") or "").strip()
                interval = int(self._cfg.get("fetch_interval", 10) or 10)
                if url:
                    try:
                        await asyncio.to_thread(self._poll_once, url)
                    except Exception as e:
                        logger.debug(f"[StatusMonitor] 拉取异常: {e}")
                await asyncio.sleep(max(2, interval))
        except asyncio.CancelledError:
            logger.info("[StatusMonitor] poller stopped")

    def _poll_once(self, url: str) -> None:
        """同步拉取一次（由 to_thread 调用，绝不阻塞事件循环）。"""
        data = None
        try:
            req = urllib.request.Request(url, method="GET")
            req.add_header("Cache-Control", "no-cache")
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.debug(f"[StatusMonitor] 拉取失败（按失联计时）: {e}")
            data = None

        now = time.time()
        if not isinstance(data, dict) or data.get("online") is False:
            self._handle_offline(now)
            return

        # ★ 失联 → 恢复：强制注入一次（内容与断联前相同也要注入，把空白补上）
        if self._offline_since:
            logger.info("[StatusMonitor] 已恢复通信，本轮强制重新注入当前状态")
            self._force_inject = True
            self._offline_since = 0.0
            self._offline_reported = False

        self._last_contact = now
        self._snapshot = data
        self._update_state(data, now)

        fg = data.get("foreground") or {}
        for app in data.get("apps") or []:
            self._note_seen(app)
        if fg.get("proc"):
            self._note_seen(fg)

    # ==================================================================
    # 当前状态 + 起点（起点 = 插件第一次读到的时刻；游戏端不报起点）
    # ==================================================================
    def _update_state(self, data: dict, now: float) -> None:
        # ① 前台：只有"可报的"前台才会成为当前前台；跳过名单里的窗口既不顶替也不清空
        fg = data.get("foreground") or {}
        proc = str(fg.get("proc") or "")
        title = self._clean_title(str(fg.get("title") or ""))
        window = str(fg.get("window") or "")
        if proc and not self._is_skipped(title, proc):
            if proc != self._fg_proc:
                self._fg_proc = proc
                self._fg_since = now
                logger.info(f"[StatusMonitor] 前台状态开始：{proc}（自 {self._hhmm(int(now))} 起）")
            self._fg_title = title
            if window:
                self._fg_window = window

        # ★ 正在报的那个应用如果已经不在"可见窗口列表"里了（被关掉），就停止 claim 它。
        #   不做这一步的话：关掉 PotPlayer、前台落回 explorer（在跳过名单里），
        #   前台行会永远停在「PotPlayer 自 xx:xx 起」——正是用户报的那个 bug。
        #   注意：只在 apps 非空时判断，避免游戏端偶发枚举为空时误清。
        apps = data.get("apps") or []
        if apps and self._fg_proc:
            running = {str(a.get("proc") or "") for a in apps}
            if self._fg_proc not in running:
                logger.info(f"[StatusMonitor] 前台状态结束：{self._fg_proc}（已不在运行）")
                self._fg_proc = ""
                self._fg_title = ""
                self._fg_since = 0.0

        # ② 媒体：起点 = 该「应用 + 歌名」第一次被读到；暂停/继续不重置（指纹不含播放状态）
        cur: dict[str, int] = {}
        for m in data.get("media") or []:
            mtitle = str(m.get("title") or "").strip()
            if not mtitle:
                continue
            key = self._media_start_key(m)
            cur[key] = self._media_since.get(key) or int(now)
        self._media_since = cur          # 消失的清掉 → 之后再出现会重新起点

        # ③ 显示器：off → on 要"重新注入 + 前台起点刷新"（中间的离开不算连续）
        state = str(data.get("display_state") or "")
        prev = self._display_state
        self._display_state = state
        if state == "off":
            self._display_on_pending = 0
        elif prev == "off" and state == "on":
            if self._fg_proc:
                self._fg_since = now      # 新的连续段，从"亮屏那一刻"算起
            else:
                self._display_on_pending = int(now)   # 没有可报前台时，用"显示器亮起"表达"人回来了"
            self._force_inject = True
            logger.info("[StatusMonitor] 显示器亮起：重新注入当前状态，前台起点刷新")

    def _note_seen(self, app: dict) -> None:
        proc = str(app.get("proc") or "")
        if not proc:
            return
        title = str(app.get("title") or "")
        rec = self._seen.get(proc)
        if rec is None:
            self._seen[proc] = {"proc": proc, "title": title, "count": 1, "last_ts": time.time()}
        else:
            rec["count"] += 1
            rec["last_ts"] = time.time()
            if title:
                rec["title"] = title

    def _handle_offline(self, now: float) -> None:
        """拉取失败：进入失联（起点 = 最后一次成功通信的时刻，所以才是"5 分钟前关机"）。"""
        if not self._last_contact:
            return
        timeout = int(self._cfg.get("offline_timeout", 30) or 30)
        if now - self._last_contact <= timeout:
            return
        if not self._offline_since:
            self._offline_since = self._last_contact
            self._offline_reported = False
            self._force_inject = True
            logger.info("[StatusMonitor] ⚠️ 游戏端失联（从最后一次成功通信算起）")

    # ==================================================================
    # 组装注入文本（页面预览与真正注入共用同一份逻辑）
    # ==================================================================
    def _skip_list(self) -> list[str]:
        raw = self._cfg.get("skip_titles")
        if not isinstance(raw, list):
            return list(DEFAULT_SKIP)
        return [str(x) for x in raw if str(x).strip()]

    def _is_skipped(self, title: str, proc: str) -> bool:
        """关键词命中**标题或进程名**都算跳过。

        页面的勾选框是按进程名提交的，所以必须同时查进程名，
        否则勾了 Taskmgr（标题是"任务管理器"）这类会跳不掉。
        """
        hay = f"{proc or ''}\n{title or ''}"
        for kw in self._skip_list():
            if kw and kw in hay:
                return True
        return False

    def _refresh_min(self) -> int:
        """注入刷新时间（分钟）。0 = 相同内容永不重复注入。"""
        try:
            return max(0, int(self._cfg.get("inject_refresh_min", DEFAULT_REFRESH_MIN)))
        except (TypeError, ValueError):
            return DEFAULT_REFRESH_MIN

    def _offline_status(self) -> str:
        return str(self._cfg.get("offline_status", "关机") or "关机")

    # ==================================================================
    # 白名单（v4.1.0）：只有名单里的 QQ / 会话才拿得到状态注入
    # ==================================================================
    def _whitelist(self) -> list[str]:
        """读出名单并归一化。

        · 条目两种写法：**QQ 号**（按发送者，任意会话都放行）或**完整会话 UMO**（只放行那个会话）。
        · 容错：用户把列表填成一整串（"123, 456"）也认。
        · **空表 = 不限制**（保持 v4.0.2 行为）——这就是"没开白名单"的语义。
        """
        raw = self._cfg.get("whitelist")
        if isinstance(raw, str):
            raw = re.split(r"[\s,，;；]+", raw)
        if not isinstance(raw, list):
            return []
        return [str(x).strip() for x in raw if str(x).strip()]

    @staticmethod
    def _identity(event) -> dict:
        """取「谁从哪个会话来的」。取不到就是空串，绝不抛异常。"""
        def call(name: str) -> str:
            fn = getattr(event, name, None)
            if not callable(fn):
                return ""
            try:
                return str(fn() or "").strip()
            except Exception as e:
                logger.debug(f"[StatusMonitor] 取 {name} 失败: {e}")
                return ""

        try:
            umo = str(getattr(event, "unified_msg_origin", "") or "").strip()
        except Exception as e:
            logger.debug(f"[StatusMonitor] 取 unified_msg_origin 失败: {e}")
            umo = ""
        return {
            "umo": umo,
            "sender_id": call("get_sender_id"),
            "platform_id": call("get_platform_id"),
        }

    def _whitelist_hit(self, event) -> tuple[bool, str, dict]:
        """返回 (是否放行, 原因, 身份)。**空名单 = 放行（不限制）**。

        ★ 精确匹配，刻意**不做子串/前缀匹配**：白名单里填 `123` 不该放过 `1234`
        （生态里常见的 `target in candidate or candidate in target` 宽松写法不能用在这里）。
        """
        ident = self._identity(event)
        wl = self._whitelist()
        if not wl:
            return True, "名单为空（不限制）", ident
        if ident["umo"] and ident["umo"] in wl:
            return True, f"命中会话 UMO：{ident['umo']}", ident
        if ident["sender_id"] and ident["sender_id"] in wl:
            return True, f"命中 QQ：{ident['sender_id']}", ident
        return False, "不在白名单", ident

    def _note_access(self, allowed: bool, reason: str, ident: dict) -> None:
        self._last_access = {
            "at": time.time(),
            "allowed": bool(allowed),
            "reason": reason,
            "umo": ident.get("umo", ""),
            "sender_id": ident.get("sender_id", ""),
            "platform_id": ident.get("platform_id", ""),
        }

    @staticmethod
    def _clean_title(title: str) -> str:
        """清掉浏览器标题的尾巴（纯展示问题，所以放插件端，游戏端只报原始事实）。

        例：'助手管理面板 和另外 6 个页面 - 个人 - Microsoft Edge' → '助手管理面板'
        """
        t = (title or "").strip()
        if not t:
            return t
        # 浏览器标题里会夹零宽字符（实测 Edge 的 "Microsoft\u200b Edge"），先清掉，否则正则匹配不上
        t = re.sub(r"[\u200b\u200c\u200d\u200e\u200f\u2060\ufeff]", "", t)
        # 顺序很重要：先剥掉尾巴「- 个人 - Microsoft Edge」，剩下的「 和另外 N 个页面」才会落在结尾
        t = re.sub(
            r"\s*[-—–]\s*[^-—–]{0,12}?\s*[-—–]\s*"
            r"(?:Microsoft\s*Edge|Google\s*Chrome|Mozilla\s*Firefox|Firefox|Brave)\s*$",
            "",
            t,
            flags=re.IGNORECASE,
        )
        t = re.sub(
            r"\s*[-—–]\s*(?:Microsoft\s*Edge|Google\s*Chrome|Mozilla\s*Firefox|Firefox|Brave)\s*$",
            "",
            t,
            flags=re.IGNORECASE,
        )
        t = re.sub(r"\s*和另外\s*\d+\s*个页面\s*$", "", t)
        return t.strip()

    @staticmethod
    def _clip(s: str, n: int) -> str:
        return s if len(s) <= n else s[: n - 1] + "…"

    @staticmethod
    def _hhmm(ts: int) -> str:
        return time.strftime("%H:%M", time.localtime(ts))

    @classmethod
    def _app_name(cls, proc: str, title: str) -> str:
        """短标题当名字（游戏名就是这样）；长标题不丢内容 → 进程名：标题前若干字。"""
        t = (title or "").strip()
        if not t:
            return proc
        if len(t) <= SHORT_TITLE_LEN:
            return t
        return f"{proc}：{t[:LONG_TITLE_KEEP]}"

    @staticmethod
    def _window_label(ev: dict) -> str:
        w = ev.get("window") or ("fullscreen" if ev.get("fullscreen") else "windowed")
        return {"fullscreen": "（全屏）", "maximized": "（最大化）"}.get(w, "")

    @staticmethod
    def _window_word(ev: dict) -> str:
        """窗口形态的词（不带括号），用于和"自 xx:xx 起"合成同一对括号。"""
        w = ev.get("window") or ("fullscreen" if ev.get("fullscreen") else "windowed")
        return {"fullscreen": "全屏", "maximized": "最大化"}.get(w, "")

    @staticmethod
    def _media_start_key(m: dict) -> str:
        """媒体**起点**指纹：应用 + 歌名，**不含播放状态**（暂停/继续不重置起点）。"""
        app = str(m.get("app") or "").replace(".exe", "")
        return f"{app}|{str(m.get('title') or '').strip()}"

    def _is_offline(self) -> bool:
        if not self._last_contact:
            return False          # 从没连上过：不喊失联
        timeout = int(self._cfg.get("offline_timeout", 30) or 30)
        return (time.time() - self._last_contact) > timeout

    def build_candidates(self) -> list[tuple[int, int, str, str]]:
        """当前状态 → 候选 [(档位, 起点, 文本, 指纹)]

        v4.0.2：候选是"**此刻还在生效的状态**"，不是历史事件。
        所以不存在"已关闭的应用还留在待注入里"这种事。
        """
        out: list[tuple[int, int, str, str]] = []

        if self._fg_proc and self._fg_since:
            name = self._app_name(self._fg_proc, self._fg_title)
            word = self._window_word({"window": self._fg_window})
            since = int(self._fg_since)
            # 形态：「GameX（全屏，自 00:50 起）」/「PotPlayer（自 01:10 起）」
            # 注意：**不写"已 N 分钟"** —— 那会让同一状态每分钟都变成"新内容"，
            # 去重/心跳就废了；AI 用"自 00:50 起"加消息自身的时间就能算出持续多久。
            inner = f"{word}，自 {self._hhmm(since)} 起" if word else f"自 {self._hhmm(since)} 起"
            out.append((TIER_APP, since, f"{name}（{inner}）", f"fg|{self._fg_proc}"))

        snap = self._snapshot or {}
        if not self._is_offline():
            for m in snap.get("media") or []:
                mtitle = str(m.get("title") or "").strip()
                if not mtitle:
                    continue
                key = self._media_start_key(m)
                since = int(self._media_since.get(key) or snap.get("ts") or time.time())
                playing = m.get("status") == "Playing"
                app = str(m.get("app") or "").replace(".exe", "")
                text = f"{app}：{mtitle}"
                if m.get("artist"):
                    text += f" - {m['artist']}"
                text += f"（{'播放中' if playing else '暂停'}，自 {self._hhmm(since)} 起）"
                tier = TIER_MEDIA_PLAYING if playing else TIER_MEDIA_PAUSED
                out.append((tier, since, text, f"media|{key}"))

        if self._display_on_pending:
            ts = int(self._display_on_pending)
            out.append((TIER_DISPLAY_ON, ts, f"{self._hhmm(ts)} 显示器亮起", "disp_on"))

        return out

    @staticmethod
    def select(items: list[tuple], max_items: int) -> list[tuple]:
        """按档优先；某档超额时**取该档起点最新的**；选完按 (档位, 起点) 正序返回。"""
        by_tier: dict[int, list] = {}
        for it in items:
            by_tier.setdefault(it[0], []).append(it)

        picked: list[tuple] = []
        for tier in sorted(by_tier):
            remain = max_items - len(picked)
            if remain <= 0:
                break
            bucket = sorted(by_tier[tier], key=lambda x: x[1])
            picked.extend(bucket[-remain:])

        picked.sort(key=lambda x: (x[0], x[1]))
        return picked

    def _finalize(self, text: str, consume: bool) -> str:
        """统一的去重/刷新。

        · 内容与上次成功注入**完全相同** → 默认要等 `inject_refresh_min` 分钟才再注入一次（心跳）；
          `inject_refresh_min = 0` → 相同内容永不重复注入。
        · 内容一变 → 立刻注入。
        · `_force_inject`（启动后第一次 / 失联恢复 / 亮屏）→ 无视去重直接注入。
        """
        if not consume:
            return text                 # 页面预览：原样返回，不改变任何状态
        if not text:
            return ""

        now = time.time()
        same = (text == self._last_inject_text)
        if same and not self._force_inject:
            refresh_min = self._refresh_min()
            if refresh_min <= 0:
                return ""
            if now - self._last_inject_at < refresh_min * 60:
                return ""

        if same and not self._force_inject:
            logger.info("[StatusMonitor] 🔁 心跳刷新（内容相同，已过注入刷新时间）")
        self._last_inject_text = text
        self._last_inject_at = now
        self._force_inject = False
        return text

    def compose(self, consume: bool) -> str:
        """组装注入文本。consume=True 表示"真的要注入出去"（会更新去重状态）。"""
        max_items = int(self._cfg.get("max_events", 3) or 3)
        max_item = int(self._cfg.get("max_item_chars", 80) or 80)
        max_total = int(self._cfg.get("max_total_chars", 200) or 200)

        snap = self._snapshot or {}

        # ① 锁定：短路独占，只在锁定文案变化时报一次
        lock = str(snap.get("manual_lock") or "").strip()
        if lock:
            text = ""
            if lock != self._announced_lock:
                text = self._clip(f"【状态】已锁定：{lock}", max_total)
            if consume:
                self._announced_lock = lock
            return self._finalize(text, consume)
        if consume:
            self._announced_lock = ""

        # ② 失联：短路独占，一次性
        if self._is_offline():
            if self._offline_reported:
                return ""
            ts = int(self._last_contact or time.time())
            text = self._clip(f"【状态】{self._hhmm(ts)} 失联（{self._offline_status()}）", max_total)
            if consume:
                self._offline_reported = True
            return self._finalize(text, consume)

        # ③ 熄屏：短路独占，一次性（下次亮屏后重置）
        if str(snap.get("display_state") or "") == "off":
            if self._display_off_reported:
                return ""
            ts = int(snap.get("ts") or time.time())
            text = self._clip(f"【状态】{self._hhmm(ts)} 显示器熄灭", max_total)
            if consume:
                self._display_off_reported = True
            return self._finalize(text, consume)
        if consume:
            self._display_off_reported = False

        # ④ 正常：当前状态抢 3 个名额
        picked = self.select(self.build_candidates(), max_items)
        lines = [f"【状态】{self._clip(tx, max_item)}" for _tier, _ts, tx, _key in picked]
        out = "\n".join(lines)
        if len(out) > max_total:
            out = out[: max_total - 1] + "…"
        if consume and self._display_on_pending and any(k == "disp_on" for _t, _s, _x, k in picked):
            self._display_on_pending = 0
        return self._finalize(out, consume)

    # ==================================================================
    # 注入
    # ==================================================================
    @filter.on_llm_request(priority=50)
    async def _inject(self, event: AstrMessageEvent, req: ProviderRequest):
        try:
            # ★★ 白名单闸门必须在 compose(consume=True) 之前 ★★
            #     compose(consume=True) 会消费状态（写 _last_inject_at、清 _force_inject、
            #     清"熄屏/失联/锁定"的一次性标志）。先 compose 再判白名单的话，
            #     被挡下的那条消息就会把这次注入**吃掉**，白名单里的人反而拿不到。
            allowed, reason, ident = self._whitelist_hit(event)
            self._note_access(allowed, reason, ident)
            if not allowed:
                logger.debug(
                    f"[StatusMonitor] 跳过注入（{reason}）："
                    f"umo={ident['umo'] or '?'} sender={ident['sender_id'] or '?'}"
                )
                return

            text = self.compose(consume=True)
            if not text:
                return
            raw = req.prompt if isinstance(req.prompt, str) else ""
            req.prompt = f"{raw}\n{text}" if raw.strip() else text
            logger.info(f"[StatusMonitor] 💉 注入 → {' / '.join(text.splitlines())}")
        except Exception as e:
            logger.warning(f"[StatusMonitor] 注入失败（已忽略）: {e}")

    # ==================================================================
    # /statustest
    # ==================================================================
    @filter.command("statustest")
    async def cmd_statustest(self, event: AstrMessageEvent):
        # ★ 白名单外的会话**不给看诊断内容**：诊断里有"这一轮会注入什么"，等于泄露活动。
        #   只回身份 + 怎么加白，正好让当事人把自己的 QQ/UMO 发过来。
        allowed, reason, ident = self._whitelist_hit(event)
        if not allowed:
            logger.info(
                f"[StatusMonitor] /statustest 被白名单挡下：umo={ident['umo'] or '?'} "
                f"sender={ident['sender_id'] or '?'}"
            )
            event.set_result(MessageEventResult().message(
                "🚪 当前会话不在状态白名单内，诊断内容已隐藏。\n"
                f"你的身份：QQ = {ident['sender_id'] or '(取不到)'}　UMO = {ident['umo'] or '(取不到)'}\n"
                "把上面任一项加进插件配置的 `whitelist` 即可放行"
                "（QQ 号 = 这个人的任何会话都放行；UMO = 只放行这一个会话）。"
            ))
            return

        snap = self._snapshot or {}
        fg = snap.get("foreground") or {}
        online = bool(self._last_contact and time.time() - self._last_contact < 60)
        now = time.time()
        lines = [
            f"🔍 **Status Monitor v{PLUGIN_VERSION} 诊断**\n",
            f"**📡 游戏端** {'在线 ✅' if online else '离线 ❌'}",
            f"  url = {self._cfg.get('game_pc_url','') or '(空!)'}",
            f"  最后通信 = {time.strftime('%H:%M:%S', time.localtime(self._last_contact)) if self._last_contact else '(从未)'}",
            f"  显示器 = {snap.get('display_state','?')}   空闲 = {snap.get('input_idle_sec','?')}s",
            f"  前台（游戏端原始）= {fg.get('proc','(无)')}  {fg.get('window','')}",
            f"  标题 = {(fg.get('title') or '')[:60]}",
        ]

        # 当前状态 + 起点（这就是真正会被注入的东西）
        lines.append("\n**🎯 当前状态（含起点）**")
        fg_name = self._app_name(self._fg_proc, self._fg_title) if self._fg_proc else "(无可报前台)"
        fg_held = f"，已 {int((now - self._fg_since) // 60)} 分钟" if self._fg_since else ""
        lines.append(
            f"  前台行: {fg_name}  "
            + (f"自 {self._hhmm(int(self._fg_since))} 起{fg_held}" if self._fg_since else "（未开始）")
        )
        if self._media_since:
            for key, since in self._media_since.items():
                lines.append(f"  媒体行: {key}  自 {self._hhmm(int(since))} 起")
        else:
            lines.append("  媒体行: (无)")

        refresh = self._refresh_min()
        lines.append("\n**⚙️ 注入策略**")
        lines.append(
            "  注入刷新时间 = " + ("0（相同内容永不重复）" if refresh <= 0 else f"{refresh} 分钟")
        )
        lines.append(
            "  上次注入 = "
            + (f"{int(now - self._last_inject_at)} 秒前" if self._last_inject_at else "(还没有)")
            + f"   下次强制注入 = {'是' if self._force_inject else '否'}"
        )
        lines.append(f"  失联 = {'是' if self._is_offline() else '否'}   熄屏已报 = {self._display_off_reported}")

        lock = str(snap.get("manual_lock") or "").strip()
        if lock:
            lines.append(f"\n🔒 **已锁定**：{lock}")

        lines.append("\n**💉 这一轮会注入**")
        preview = self.compose(consume=False)
        lines.append(f"```\n{preview or '(无)'}\n```")

        lines.append("**🧩 当前候选（抢 3 个名额）**")
        cands = self.build_candidates()
        if not cands:
            lines.append("  (无)")
        for tier, ts, tx, _key in cands:
            lines.append(f"  档{tier}  {self._hhmm(int(ts))}  {tx}")

        lines.append("\n**🚪 白名单**（名单里的 QQ / 会话才拿得到状态注入）")
        wl = self._whitelist()
        lines.append("  名单 = " + ("、".join(wl) if wl else "(空 → 不限制，谁都能注入)"))
        lines.append(
            f"  你 = QQ {ident['sender_id'] or '(取不到)'} ｜ UMO {ident['umo'] or '(取不到)'}"
        )
        lines.append(f"  判定 = ✅ 放行（{reason}）")

        lines.append("\n**🚫 跳过名单**（= 不算「我的活动」的窗口）")
        lines.append("  " + ("、".join(self._skip_list()) or "(空)"))

        event.set_result(MessageEventResult().message("\n".join(lines)))

    # ==================================================================
    # WebUI 页面后端
    # ==================================================================
    def _register_web_apis(self):
        try:
            register = self.context.register_web_api
        except AttributeError:
            logger.warning("[StatusMonitor] 当前 AstrBot 不支持 register_web_api，页面不可用")
            return
        register(f"/{PLUGIN_NAME}/overview", self.api_overview, ["GET"], "状态总览")
        register(f"/{PLUGIN_NAME}/skip", self.api_save_skip, ["POST"], "保存跳过名单")
        register(f"/{PLUGIN_NAME}/refresh", self.api_refresh, ["POST"], "立即拉取一次")
        logger.info("[StatusMonitor] WebUI 页面 API 已注册")

    def _overview(self) -> dict:
        snap = self._snapshot or {}
        fg = snap.get("foreground") or {}
        now = time.time()
        age = (now - self._last_contact) if self._last_contact else None
        return {
            "version": PLUGIN_VERSION,
            "config": {
                "game_pc_url": self._cfg.get("game_pc_url", ""),
                "fetch_interval": self._cfg.get("fetch_interval", 10),
                "max_events": self._cfg.get("max_events", 3),
                "max_item_chars": self._cfg.get("max_item_chars", 80),
                "max_total_chars": self._cfg.get("max_total_chars", 200),
                "offline_timeout": self._cfg.get("offline_timeout", 30),
                "offline_status": self._cfg.get("offline_status", "关机"),
                "inject_refresh_min": self._refresh_min(),
            },
            "online": bool(age is not None and age < 60),
            "offline": self._is_offline(),
            "last_contact_age": round(age, 1) if age is not None else None,
            # ★ 当前状态 + 起点（页面主角）
            "fg_state": {
                "proc": self._fg_proc,
                "title": self._fg_title,
                "window": self._fg_window,
                "since": int(self._fg_since) if self._fg_since else None,
                "since_hhmm": self._hhmm(int(self._fg_since)) if self._fg_since else "",
                "held_sec": int(now - self._fg_since) if self._fg_since else None,
            },
            "media_state": [
                {
                    "key": key,
                    "since": since,
                    "since_hhmm": self._hhmm(int(since)),
                    "held_sec": int(now - since),
                }
                for key, since in self._media_since.items()
            ],
            "last_inject_age": round(now - self._last_inject_at, 1) if self._last_inject_at else None,
            "force_next": self._force_inject,
            # 游戏端原始事实
            "foreground": fg,
            "display_state": snap.get("display_state", "unknown"),
            "input_idle_sec": snap.get("input_idle_sec"),
            "manual_lock": snap.get("manual_lock", ""),
            "apps": snap.get("apps") or [],
            "media": snap.get("media") or [],
            # 游戏端 v4.0.2+ 的新鲜度字段（有就透传：页面能看出"在线但数据是死的"）
            "game": {
                "app_version": snap.get("app_version"),
                "check_interval": snap.get("check_interval"),
                "collect_age_sec": snap.get("collect_age_sec"),
                "collect_stalled": snap.get("collect_stalled"),
                "media_age_sec": snap.get("media_age_sec"),
                "media_timeouts": snap.get("media_timeouts"),
                "media_mgr_timeouts": snap.get("media_mgr_timeouts"),
                "media_prop_timeouts": snap.get("media_prop_timeouts"),
                "media_error": snap.get("media_error"),
                "manager_cached": snap.get("manager_cached"),
                "collector_recoveries": snap.get("collector_recoveries"),
                "process_restarts": snap.get("process_restarts"),
            },
            "seen": sorted(self._seen.values(), key=lambda r: -r.get("count", 0)),
            "skip": self._skip_list(),
            # ★ 聊天侧白名单（v4.1.0）：空表 = 不限制
            "whitelist": self._whitelist(),
            "last_access": self._last_access,
            "preview": self.compose(consume=False),
            "candidates": [
                {"tier": t, "since": ts, "hhmm": self._hhmm(int(ts)), "text": tx}
                for t, ts, tx, _key in self.build_candidates()
            ],
        }

    async def api_overview(self):
        return json_response(self._overview())

    async def api_save_skip(self):
        payload = await request.json(default={})
        skip = payload.get("skip")
        if not isinstance(skip, list):
            return error_response("skip 必须是数组")
        cleaned = [str(x).strip() for x in skip if str(x).strip()]
        self._cfg["skip_titles"] = cleaned
        try:
            if hasattr(self._cfg, "save_config"):
                self._cfg.save_config()
            elif hasattr(self._cfg, "save_config_async"):
                await self._cfg.save_config_async()
        except Exception as e:
            logger.warning(f"[StatusMonitor] 保存跳过名单失败: {e}")
            return error_response(f"保存失败: {e}")
        logger.info(f"[StatusMonitor] 跳过名单已更新: {cleaned}")
        return json_response({"saved": True, "skip": cleaned})

    async def api_refresh(self):
        url = str(self._cfg.get("game_pc_url", "") or "").strip()
        if not url:
            return error_response("game_pc_url 为空")
        try:
            await asyncio.to_thread(self._poll_once, url)
        except Exception as e:
            return error_response(f"拉取失败: {e}")
        return json_response(self._overview())

    async def terminate(self):
        try:
            if self._poller is not None:
                self._poller.cancel()
        except Exception as e:
            logger.debug(f"[StatusMonitor] 停止轮询任务失败: {e}")
        logger.info("[StatusMonitor] terminated")
