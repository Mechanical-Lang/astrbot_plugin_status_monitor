"""状态机：把采集端快照化成「当前状态 + 起点」。

这一层**不知道 AstrBot 存在**，只认 dict 快照与时间；日志通过 `log` 回调注入，
所以离线测试里可以完全不接日志。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .text import clean_title, hhmm, media_start_key


@dataclass
class MonitorState:
    # ---- 采集端 ----
    snapshot: dict | None = None          # 最近一次快照（采集端原始事实）
    seen: dict[str, dict] = field(default_factory=dict)   # proc -> {proc,title,count,last_ts}
    last_contact: float = 0.0             # 最后一次成功通信

    # ---- 当前状态 + 起点 ----
    fg_proc: str = ""                     # 当前"可报的"前台进程（跳过名单里的不参与）
    fg_title: str = ""                    # 它的标题（内容变了会更新文本，但不重置起点）
    fg_window: str = "windowed"
    fg_since: float = 0.0                 # 起点（unix 秒）
    media_since: dict[str, int] = field(default_factory=dict)  # "app|歌名" -> 起点
    display_state: str = ""               # 上一次看到的显示器状态（用来识别 off→on）
    display_on_pending: int = 0           # 待报的"显示器亮起"（只在没有可报前台时用）
    display_off_reported: bool = False

    # ---- 短路独占的一次性标志 ----
    announced_lock: str = ""
    offline_since: float = 0.0            # >0 表示处于失联（值是最后一次成功通信的时刻）
    offline_reported: bool = False

    # ---- 注入去重 ----
    last_inject_text: str = ""
    last_inject_at: float = 0.0
    force_inject: bool = True             # 启动后第一次必注入；失联恢复/亮屏也会置位

    # ---- 白名单诊断 ----
    last_access: dict = field(default_factory=dict)

    # ------------------------------------------------------------ 快照 → 状态
    def update(self, data: dict, now: float, is_skipped, log=None) -> None:
        """处理一次成功拉取的快照。"""
        # ① 前台：只有"可报的"前台才会成为当前前台；跳过名单里的窗口既不顶替也不清空
        fg = data.get("foreground") or {}
        proc = str(fg.get("proc") or "")
        title = clean_title(str(fg.get("title") or ""))
        window = str(fg.get("window") or "")
        if proc and not is_skipped(title, proc):
            if proc != self.fg_proc:
                self.fg_proc = proc
                self.fg_since = now
                if log:
                    log(f"前台状态开始：{proc}（自 {hhmm(int(now))} 起）")
            self.fg_title = title
            if window:
                self.fg_window = window

        # ★ 正在报的那个应用如果已经不在"可见窗口列表"里了（被关掉），就停止 claim 它。
        #   不做这一步的话：关掉 PotPlayer、前台落回 explorer（在跳过名单里），
        #   前台行会永远停在「PotPlayer 自 xx:xx 起」——正是用户报的那个 bug。
        #   注意：只在 apps 非空时判断，避免采集端偶发枚举为空时误清。
        apps = data.get("apps") or []
        if apps and self.fg_proc:
            running = {str(a.get("proc") or "") for a in apps}
            if self.fg_proc not in running:
                if log:
                    log(f"前台状态结束：{self.fg_proc}（已不在运行）")
                self.fg_proc = ""
                self.fg_title = ""
                self.fg_since = 0.0

        # ② 媒体：起点 = 该「应用 + 歌名」第一次被读到；暂停/继续不重置（指纹不含播放状态）
        cur: dict[str, int] = {}
        for m in data.get("media") or []:
            if not str(m.get("title") or "").strip():
                continue
            key = media_start_key(m)
            cur[key] = self.media_since.get(key) or int(now)
        self.media_since = cur       # 消失的清掉 → 之后再出现会重新起点

        # ③ 显示器：off → on 要"重新注入 + 前台起点刷新"（中间的离开不算连续）
        state = str(data.get("display_state") or "")
        prev = self.display_state
        self.display_state = state
        if state == "off":
            self.display_on_pending = 0
        elif prev == "off" and state == "on":
            if self.fg_proc:
                self.fg_since = now   # 新的连续段，从"亮屏那一刻"算起
            else:
                self.display_on_pending = int(now)  # 没有可报前台时，用"显示器亮起"表达"人回来了"
            self.force_inject = True
            if log:
                log("显示器亮起：重新注入当前状态，前台起点刷新")

    def note_seen(self, app: dict, now: float | None = None) -> None:
        proc = str(app.get("proc") or "")
        if not proc:
            return
        now = time.time() if now is None else now
        title = str(app.get("title") or "")
        rec = self.seen.get(proc)
        if rec is None:
            self.seen[proc] = {"proc": proc, "title": title, "count": 1, "last_ts": now}
        else:
            rec["count"] += 1
            rec["last_ts"] = now
            if title:
                rec["title"] = title

    # ------------------------------------------------------------ 失联
    def handle_offline(self, now: float, timeout: int, log=None) -> None:
        """拉取失败：进入失联（起点 = 最后一次成功通信的时刻，所以才是"5 分钟前关机"）。"""
        if not self.last_contact:
            return
        if now - self.last_contact <= timeout:
            return
        if not self.offline_since:
            self.offline_since = self.last_contact
            self.offline_reported = False
            self.force_inject = True
            if log:
                log("⚠️ 采集端失联（从最后一次成功通信算起）")

    def mark_recovered(self, log=None) -> None:
        """失联 → 恢复：强制注入一次（内容与断联前相同也要注入，把空白补上）。"""
        if not self.offline_since:
            return
        if log:
            log("已恢复通信，本轮强制重新注入当前状态")
        self.force_inject = True
        self.offline_since = 0.0
        self.offline_reported = False

    def is_offline(self, timeout: int, now: float | None = None) -> bool:
        if not self.last_contact:
            return False   # 从没连上过：不喊失联
        now = time.time() if now is None else now
        return (now - self.last_contact) > timeout
