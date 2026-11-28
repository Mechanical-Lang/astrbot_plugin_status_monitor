"""组装注入文本：候选 → 选名额 → 去重/心跳 → 一行行文本。

纯逻辑，不 import AstrBot；`compose(rt, consume=False)` 只读不写状态，页面预览用的就是它。
"""

from __future__ import annotations

import time

from .constants import (
    TIER_APP,
    TIER_DISPLAY_ON,
    TIER_MEDIA_PAUSED,
    TIER_MEDIA_PLAYING,
)
from .runtime import Runtime
from .text import app_name, clip, hhmm, media_start_key, window_word


def build_candidates(rt: Runtime) -> list[tuple[int, int, str, str]]:
    """当前状态 → 候选 [(档位, 起点, 文本, 指纹)]

    候选是"**此刻还在生效的状态**"，不是历史事件。
    所以不存在"已关闭的应用还留在待注入里"这种事。
    """
    st = rt.state
    out: list[tuple[int, int, str, str]] = []

    if st.fg_proc and st.fg_since:
        name = app_name(st.fg_proc, st.fg_title)
        word = window_word({"window": st.fg_window})
        since = int(st.fg_since)
        # 形态：「GameX（全屏，自 00:50 起）」/「PotPlayer（自 01:10 起）」
        # 注意：**不写"已 N 分钟"** —— 那会让同一状态每分钟都变成"新内容"，
        # 去重/心跳就废了；AI 用"自 00:50 起"加消息自身的时间就能算出持续多久。
        inner = f"{word}，自 {hhmm(since)} 起" if word else f"自 {hhmm(since)} 起"
        out.append((TIER_APP, since, f"{name}（{inner}）", f"fg|{st.fg_proc}"))

    snap = st.snapshot or {}
    if not rt.is_offline():
        for m in snap.get("media") or []:
            mtitle = str(m.get("title") or "").strip()
            if not mtitle:
                continue
            key = media_start_key(m)
            since = int(st.media_since.get(key) or snap.get("ts") or time.time())
            playing = m.get("status") == "Playing"
            app = str(m.get("app") or "").replace(".exe", "")
            text = f"{app}：{mtitle}"
            if m.get("artist"):
                text += f" - {m['artist']}"
            text += f"（{'播放中' if playing else '暂停'}，自 {hhmm(since)} 起）"
            tier = TIER_MEDIA_PLAYING if playing else TIER_MEDIA_PAUSED
            out.append((tier, since, text, f"media|{key}"))

    if st.display_on_pending:
        ts = int(st.display_on_pending)
        out.append((TIER_DISPLAY_ON, ts, f"{hhmm(ts)} 显示器亮起", "disp_on"))

    return out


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


def finalize(rt: Runtime, text: str, consume: bool, log=None) -> str:
    """统一的去重/刷新。

    · 内容与上次成功注入**完全相同** → 默认要等 `inject_refresh_min` 分钟才再注入一次（心跳）；
      `inject_refresh_min = 0` → 相同内容永不重复注入。
    · 内容一变 → 立刻注入。
    · `force_inject`（启动后第一次 / 失联恢复 / 亮屏）→ 无视去重直接注入。
    """
    if not consume:
        return text                 # 页面预览：原样返回，不改变任何状态
    if not text:
        return ""

    st = rt.state
    now = time.time()
    same = text == st.last_inject_text
    if same and not st.force_inject:
        refresh_min = rt.refresh_min
        if refresh_min <= 0:
            return ""
        if now - st.last_inject_at < refresh_min * 60:
            return ""
        if log:
            log("🔁 心跳刷新（内容相同，已过注入刷新时间）")

    st.last_inject_text = text
    st.last_inject_at = now
    st.force_inject = False
    return text


def compose(rt: Runtime, consume: bool, log=None) -> str:
    """组装注入文本。consume=True 表示"真的要注入出去"（会更新去重状态）。"""
    st = rt.state
    snap = st.snapshot or {}
    max_total = rt.max_total_chars

    # ① 锁定：短路独占，只在锁定文案变化时报一次
    lock = str(snap.get("manual_lock") or "").strip()
    if lock:
        text = ""
        if lock != st.announced_lock:
            text = clip(f"【状态】已锁定：{lock}", max_total)
        if consume:
            st.announced_lock = lock
        return finalize(rt, text, consume, log)
    if consume:
        st.announced_lock = ""

    # ② 失联：短路独占，一次性
    if rt.is_offline():
        if st.offline_reported:
            return ""
        ts = int(st.last_contact or time.time())
        text = clip(f"【状态】{hhmm(ts)} 失联（{rt.offline_status}）", max_total)
        if consume:
            st.offline_reported = True
        return finalize(rt, text, consume, log)

    # ③ 熄屏：短路独占，一次性（下次亮屏后重置）
    if str(snap.get("display_state") or "") == "off":
        if st.display_off_reported:
            return ""
        ts = int(snap.get("ts") or time.time())
        text = clip(f"【状态】{hhmm(ts)} 显示器熄灭", max_total)
        if consume:
            st.display_off_reported = True
        return finalize(rt, text, consume, log)
    if consume:
        st.display_off_reported = False

    # ④ 正常：当前状态抢 max_events 个名额
    picked = select(build_candidates(rt), rt.max_events)
    lines = [f"【状态】{clip(tx, rt.max_item_chars)}" for _tier, _ts, tx, _key in picked]
    out = "\n".join(lines)
    if len(out) > max_total:
        out = out[: max_total - 1] + "…"
    if consume and st.display_on_pending and any(k == "disp_on" for _t, _s, _x, k in picked):
        st.display_on_pending = 0
    return finalize(rt, out, consume, log)
