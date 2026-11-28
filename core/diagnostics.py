"""`/statustest` 的诊断文本。

把"这一轮会注入什么、为什么"摊开给人看；内容等同活动轨迹，所以调用方**必须先过白名单**。
"""

from __future__ import annotations

import time

from .compose import build_candidates, compose
from .runtime import Runtime
from .text import clip, hhmm


def render(rt: Runtime, version: str, ident: dict, reason: str) -> str:
    st = rt.state
    snap = st.snapshot or {}
    fg = snap.get("foreground") or {}
    online = bool(st.last_contact and time.time() - st.last_contact < 60)
    now = time.time()

    lines = [
        f"🔍 **Status Monitor v{version} 诊断**\n",
        f"**📡 采集端** {'在线 ✅' if online else '离线 ❌'}",
        f"  url = {rt.cfg.get('game_pc_url', '') or '(空!)'}",
        f"  最后通信 = {time.strftime('%H:%M:%S', time.localtime(st.last_contact)) if st.last_contact else '(从未)'}",
        f"  显示器 = {snap.get('display_state', '?')}   空闲 = {snap.get('input_idle_sec', '?')}s",
        f"  前台（采集端原始）= {fg.get('proc', '(无)')}  {fg.get('window', '')}",
        f"  标题 = {(fg.get('title') or '')[:60]}",
    ]

    # 当前状态 + 起点（这就是真正会被注入的东西）
    lines.append("\n**🎯 当前状态（含起点）**")
    from .text import app_name

    fg_name = app_name(st.fg_proc, st.fg_title) if st.fg_proc else "(无可报前台)"
    fg_held = f"，已 {int((now - st.fg_since) // 60)} 分钟" if st.fg_since else ""
    lines.append(
        f"  前台行: {fg_name}  "
        + (f"自 {hhmm(int(st.fg_since))} 起{fg_held}" if st.fg_since else "（未开始）")
    )
    if st.media_since:
        for key, since in st.media_since.items():
            lines.append(f"  媒体行: {key}  自 {hhmm(int(since))} 起")
    else:
        lines.append("  媒体行: (无)")

    lines.append("\n**⚙️ 注入策略**")
    lines.append("  注入刷新时间 = " + ("0（相同内容永不重复）" if rt.refresh_min <= 0 else f"{rt.refresh_min} 分钟"))
    lines.append(
        "  上次注入 = "
        + (f"{int(now - st.last_inject_at)} 秒前" if st.last_inject_at else "(还没有)")
        + f"   下次强制注入 = {'是' if st.force_inject else '否'}"
    )
    lines.append(f"  失联 = {'是' if rt.is_offline() else '否'}   熄屏已报 = {st.display_off_reported}")

    lock = str(snap.get("manual_lock") or "").strip()
    if lock:
        lines.append(f"\n🔒 **已锁定**：{lock}")

    lines.append("\n**💉 这一轮会注入**")
    preview = compose(rt, consume=False)
    lines.append(f"```\n{preview or '(无)'}\n```")

    lines.append("**🧩 当前候选（抢名额）**")
    cands = build_candidates(rt)
    if not cands:
        lines.append("  (无)")
    for tier, ts, tx, _key in cands:
        lines.append(f"  档{tier}  {hhmm(int(ts))}  {clip(tx, 60)}")

    lines.append("\n**🚪 白名单**（名单里的 QQ / 会话才拿得到状态注入）")
    wl = rt.whitelist
    lines.append("  名单 = " + ("、".join(wl) if wl else "(空 → 不限制，谁都能注入)"))
    lines.append(f"  你 = QQ {ident.get('sender_id') or '(取不到)'} ｜ UMO {ident.get('umo') or '(取不到)'}")
    lines.append(f"  判定 = ✅ 放行（{reason}）")

    lines.append("\n**🚫 跳过名单**（= 不算「我的活动」的窗口）")
    lines.append("  " + ("、".join(rt.skip_list) or "(空)"))
    return "\n".join(lines)
