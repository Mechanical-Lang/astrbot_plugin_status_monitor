#!/usr/bin/env python3
"""
inject_preview.py —— 插件端「注入文本」机制的离线原型

用途：在**不改动线上插件**的前提下，用**真实游戏端数据**验证：
  1. "媒体也算进 3 条、按同一机制抢名额" 到底是什么效果
  2. 「开始玩 X」/「启动 X」怎么区分（靠事件上的 fullscreen）
  3. 每条 ≤80 字、整段 ≤200 字的截断效果

它只做纯函数式的组装，不依赖 AstrBot，可单独跑：
    python inject_preview.py http://192.168.1.10:5000/status
"""

import json
import sys
import time
import urllib.request

MAX_ITEMS = 3          # 注入条数上限（max_events）
MAX_ITEM_CHARS = 80    # 单条上限
MAX_TOTAL_CHARS = 200  # 整段上限

# 候选分档（数字越小越优先；同档按时间旧→新）
TIER_DISPLAY = 1       # 熄屏/亮屏
TIER_APP = 2           # 前台启动
TIER_MEDIA_PLAYING = 3  # 正在播放
TIER_MEDIA_PAUSED = 4   # 暂停


def fetch(url: str) -> dict:
    req = urllib.request.Request(url, method="GET")
    req.add_header("Cache-Control", "no-cache")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def hhmm(ts: int) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def app_name(proc: str, title: str) -> str:
    """应用名：标题短就用标题（更贴近人话），标题太长（网页/文件路径）就退回进程名。"""
    t = (title or "").strip()
    return t if 0 < len(t) <= 20 else proc


def window_label(e) -> str:
    """
    窗口状态标签。新一代游戏端上报 window 三档；老版本只有 fullscreen 布尔，做兼容。
    标签只作为**事实**附在条目后，**不写"开始玩"或"在看"** —— 由 LLM 自己判断这是什么活动。
    windowed（普通窗口）不加标注，减少噪音。
    """
    w = e.get("window")
    if not w:
        w = "fullscreen" if e.get("fullscreen") else "windowed"
    return {"fullscreen": "（全屏）", "maximized": "（最大化）"}.get(w, "")


def build_items(events, media, now_ts):
    """把事件与媒体会话变成候选条目 [(档位, 时间, 文本), ...]"""
    items = []

    for e in events:
        kind = e.get("kind")
        if kind == "display_off":
            items.append((TIER_DISPLAY, e["ts"], f"{hhmm(e['ts'])} 显示器熄灭"))
        elif kind == "display_on":
            items.append((TIER_DISPLAY, e["ts"], f"{hhmm(e['ts'])} 显示器亮起"))
        elif kind == "app_start":
            nm = app_name(e.get("proc", ""), e.get("title", ""))
            items.append((TIER_APP, e["ts"], f"{hhmm(e['ts'])} {nm}{window_label(e)}"))

    for m in media:
        title = (m.get("title") or "").strip()
        if not title:
            continue
        playing = m.get("status") == "Playing"
        app = (m.get("app") or "").replace(".exe", "")
        text = f"{app}：{title}"
        if m.get("artist"):
            text += f" - {m['artist']}"
        if not playing:
            text += "（暂停）"
        items.append((TIER_MEDIA_PLAYING if playing else TIER_MEDIA_PAUSED, now_ts, text))

    items.sort(key=lambda x: (x[0], x[1]))
    return items


def select(items, max_items):
    """
    选条目：**按档位优先；某一档超出剩余名额时，取该档里最新的**。
    选完再按时间正序返回（显示顺序 = 发生的先后）。

    为什么不是"直接取最旧的 N 条"：插件重启后游标丢失、回退取一段积压时，
    取最旧的会把十分钟前的事当成刚发生的，最近发生的关键事件（比如刚开游戏）反而被丢。
    """
    by_tier = {}
    for tier, ts, text in items:
        by_tier.setdefault(tier, []).append((tier, ts, text))

    picked = []
    for tier in sorted(by_tier):
        remain = max_items - len(picked)
        if remain <= 0:
            break
        bucket = sorted(by_tier[tier], key=lambda x: x[1])   # 档内按时间正序
        picked.extend(bucket[-remain:])                      # 名额不够就留最新的

    picked.sort(key=lambda x: (x[0], x[1]))                  # 显示：按档、再按时间正序
    return picked


def compose(events, media, now_ts, manual_lock="") -> tuple[str, list]:
    """返回 (注入文本, 明细列表)"""
    # 锁定 = 最高优先级：直接短路
    if manual_lock.strip():
        text = clip(f"【状态】已锁定：{manual_lock.strip()}", MAX_TOTAL_CHARS)
        return text, [("LOCK", 0, text)]

    items = build_items(events, media, now_ts)
    picked = select(items, MAX_ITEMS)

    lines, detail = [], []
    for tier, ts, text in picked:
        clipped = clip(text, MAX_ITEM_CHARS)
        detail.append((tier, len(text), clipped))
        lines.append(f"【状态】{clipped}")

    out = "\n".join(lines)
    if len(out) > MAX_TOTAL_CHARS:
        out = out[: MAX_TOTAL_CHARS - 1] + "…"
    return out, detail


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.1.10:5000/status"

    snap = fetch(url + "?since=0")
    events = snap.get("events_since_cursor", [])
    media = snap.get("media", [])
    now_ts = snap.get("ts", int(time.time()))

    print("=" * 78)
    print("原始素材")
    print("=" * 78)
    fg = snap.get("foreground") or {}
    fgw = fg.get("window") or ("fullscreen" if fg.get("fullscreen") else "windowed")
    print(f"  前台      : {fg.get('proc')}  ({fg.get('title','')[:50]})  window={fgw}")
    print(f"  manual_lock: '{snap.get('manual_lock','')}'")
    print(f"  事件 {len(events)} 条:")
    for e in events:
        print(f"     [{e['id']:>2}] {hhmm(e['ts'])} {e['kind']:<12} {window_label(e):<8} "
              f"{(e.get('title') or e.get('proc') or '')[:50]}")
    print(f"  媒体 {len(media)} 条:")
    for m in media:
        print(f"     [{m.get('status'):<8}] {m.get('app')} - {m.get('title')}")

    items = build_items(events, media, now_ts)
    picked = select(items, MAX_ITEMS)
    picked_keys = {(t, ts, tx) for t, ts, tx in picked}
    print()
    print("=" * 78)
    print("候选排序（档位越小越优先；某档超额时取该档最新的）")
    print("=" * 78)
    tier_name = {1: "①熄屏/亮屏", 2: "②前台启动", 3: "③媒体-播放中", 4: "④媒体-暂停"}
    for it in items:
        mark = "✅ 选中" if (it[0], it[1], it[2]) in picked_keys else "   落选"
        print(f"  {mark}  {tier_name[it[0]]}  {it[2]}")

    text, detail = compose(events, media, now_ts, snap.get("manual_lock", ""))
    print()
    print("=" * 78)
    print("最终注入文本")
    print("=" * 78)
    for line in text.split("\n"):
        print("  " + line)
    print()
    print(f"  条目数 {len(detail)} / {MAX_ITEMS}   整段 {len(text)} / {MAX_TOTAL_CHARS} 字")
    for tier, raw_len, clipped in detail:
        flag = "  ← 已截断" if raw_len > MAX_ITEM_CHARS else ""
        print(f"     原始 {raw_len:>3} 字 → 实际 {len(clipped):>3} 字{flag}")


if __name__ == "__main__":
    main()
