"""页面后端的数据视图：`/overview` 返回的整份 JSON。

字段只增不减：页面按需取，缺字段不该让它崩。
"""

from __future__ import annotations

import time

from .compose import build_candidates, compose
from .constants import PLUGIN_VERSION
from .runtime import Runtime
from .text import hhmm


def build_overview(rt: Runtime, compose_preview) -> dict:
    """`compose_preview` 由调用方传入（通常就是 `core.compose.compose`，避免重复 import）。"""
    st = rt.state
    snap = st.snapshot or {}
    fg = snap.get("foreground") or {}
    now = time.time()
    age = (now - st.last_contact) if st.last_contact else None

    cfg = rt.cfg
    return {
        "version": PLUGIN_VERSION,
        "config": {
            "game_pc_url": cfg.get("game_pc_url", ""),
            "fetch_interval": rt.fetch_interval,
            "max_events": rt.max_events,
            "max_item_chars": rt.max_item_chars,
            "max_total_chars": rt.max_total_chars,
            "offline_timeout": rt.offline_timeout,
            "offline_status": rt.offline_status,
            "inject_refresh_min": rt.refresh_min,
        },
        "online": bool(age is not None and age < 60),
        "offline": rt.is_offline(),
        "last_contact_age": round(age, 1) if age is not None else None,
        # ★ 当前状态 + 起点（页面主角）
        "fg_state": {
            "proc": st.fg_proc,
            "title": st.fg_title,
            "window": st.fg_window,
            "since": int(st.fg_since) if st.fg_since else None,
            "since_hhmm": hhmm(int(st.fg_since)) if st.fg_since else "",
            "held_sec": int(now - st.fg_since) if st.fg_since else None,
        },
        "media_state": [
            {
                "key": key,
                "since": since,
                "since_hhmm": hhmm(int(since)),
                "held_sec": int(now - since),
            }
            for key, since in st.media_since.items()
        ],
        "last_inject_age": round(now - st.last_inject_at, 1) if st.last_inject_at else None,
        "force_next": st.force_inject,
        # 采集端原始事实
        "foreground": fg,
        "display_state": snap.get("display_state", "unknown"),
        "input_idle_sec": snap.get("input_idle_sec"),
        "manual_lock": snap.get("manual_lock", ""),
        "apps": snap.get("apps") or [],
        "media": snap.get("media") or [],
        # 采集端 v4.0.2+ 的新鲜度字段（有就透传：页面能看出"在线但数据是死的"）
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
        "seen": sorted(st.seen.values(), key=lambda r: -r.get("count", 0)),
        "skip": rt.skip_list,
        # ★ 聊天侧白名单：空表 = 不限制
        "whitelist": list(getattr(rt, "whitelist", []) or []),
        "last_access": st.last_access,
        "preview": compose_preview(rt, consume=False),
        "candidates": [
            {"tier": t, "since": ts, "hhmm": hhmm(int(ts)), "text": tx}
            for t, ts, tx, _key in build_candidates(rt)
        ],
    }
