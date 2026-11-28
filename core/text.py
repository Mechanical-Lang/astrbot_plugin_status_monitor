"""文本与窗口字段的纯函数。

全部无状态、不依赖 AstrBot、不依赖插件对象，方便单独测试。
"""

from __future__ import annotations

import re
import time

from .constants import LONG_TITLE_KEEP, SHORT_TITLE_LEN

# 浏览器标题里的零宽字符（实测 Edge 的 "Microsoft\u200b Edge"）
_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\u2060\ufeff]")

# 「页面标题 - 个人 - Microsoft Edge」这种尾巴
_BROWSER_TAIL_LONG = re.compile(
    r"\s*[-—–]\s*[^-—–]{0,12}?\s*[-—–]\s*"
    r"(?:Microsoft\s*Edge|Google\s*Chrome|Mozilla\s*Firefox|Firefox|Brave)\s*$",
    re.IGNORECASE,
)
_BROWSER_TAIL_SHORT = re.compile(
    r"\s*[-—–]\s*(?:Microsoft\s*Edge|Google\s*Chrome|Mozilla\s*Firefox|Firefox|Brave)\s*$",
    re.IGNORECASE,
)
_TAB_COUNT = re.compile(r"\s*和另外\s*\d+\s*个页面\s*$")


def clean_title(title: str) -> str:
    """清掉浏览器标题的尾巴（纯展示问题，所以放插件端，采集端只报原始事实）。

    例：'助手管理面板 和另外 6 个页面 - 个人 - Microsoft Edge' → '助手管理面板'
    """
    t = (title or "").strip()
    if not t:
        return t
    t = _ZERO_WIDTH.sub("", t)
    # 顺序很重要：先剥掉尾巴「- 个人 - Microsoft Edge」，剩下的「 和另外 N 个页面」才会落在结尾
    t = _BROWSER_TAIL_LONG.sub("", t)
    t = _BROWSER_TAIL_SHORT.sub("", t)
    t = _TAB_COUNT.sub("", t)
    return t.strip()


def clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def hhmm(ts: int) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def app_name(proc: str, title: str) -> str:
    """短标题当名字（游戏名就是这样）；长标题不丢内容 → 进程名：标题前若干字。"""
    t = (title or "").strip()
    if not t:
        return proc
    if len(t) <= SHORT_TITLE_LEN:
        return t
    return f"{proc}：{t[:LONG_TITLE_KEEP]}"


def window_label(ev: dict) -> str:
    """带括号的窗口形态，例如「（全屏）」。"""
    w = ev.get("window") or ("fullscreen" if ev.get("fullscreen") else "windowed")
    return {"fullscreen": "（全屏）", "maximized": "（最大化）"}.get(w, "")


def window_word(ev: dict) -> str:
    """不带括号的窗口形态词，用于和"自 xx:xx 起"合成同一对括号。"""
    w = ev.get("window") or ("fullscreen" if ev.get("fullscreen") else "windowed")
    return {"fullscreen": "全屏", "maximized": "最大化"}.get(w, "")


def media_start_key(m: dict) -> str:
    """媒体**起点**指纹：应用 + 歌名，**不含播放状态**（暂停/继续不重置起点）。"""
    app = str(m.get("app") or "").replace(".exe", "")
    return f"{app}|{str(m.get('title') or '').strip()}"


def parse_skip_list(raw) -> list[str]:
    """跳过名单归一化；配置缺失或类型不对时回落到默认值。"""
    from .constants import DEFAULT_SKIP

    if not isinstance(raw, list):
        return list(DEFAULT_SKIP)
    return [str(x) for x in raw if str(x).strip()]


def is_skipped(title: str, proc: str, skip_list: list[str]) -> bool:
    """关键词命中**标题或进程名**都算跳过。

    页面的勾选框是按进程名提交的，所以必须同时查进程名，
    否则勾了 Taskmgr（标题是"任务管理器"）这类会跳不掉。
    """
    hay = f"{proc or ''}\n{title or ''}"
    for kw in skip_list:
        if kw and kw in hay:
            return True
    return False
