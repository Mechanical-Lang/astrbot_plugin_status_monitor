"""白名单：谁、从哪个会话，能拿到状态。

★ 判定是**精确匹配**，刻意不做子串/前缀：名单里填 `123` 不该放过 `1234`
（生态里常见的 `target in candidate or candidate in target` 宽松写法不能用在这里，隐私闸门）。
"""

from __future__ import annotations

import re
import time

_SPLIT = re.compile(r"[\s,，;；]+")


def parse_whitelist(raw) -> list[str]:
    """读出名单并归一化。

    · 条目两种写法：**QQ 号**（按发送者，任意会话都放行）或**完整会话 UMO**（只放行那个会话）。
    · 容错：用户把列表填成一整串（"123, 456"）也认。
    · **空表 = 不限制**（保持 v4.0.2 行为）——这就是"没开白名单"的语义。
    """
    if isinstance(raw, str):
        raw = _SPLIT.split(raw)
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x).strip()]


def identity(event, log=None) -> dict:
    """取「谁从哪个会话来的」。取不到就是空串，绝不抛异常。"""
    def call(name: str) -> str:
        fn = getattr(event, name, None)
        if not callable(fn):
            return ""
        try:
            return str(fn() or "").strip()
        except Exception as e:      # noqa: BLE001  事件对象是外部实现，任何异常都不能向外冒
            if log:
                log(f"取 {name} 失败: {e}")
            return ""

    try:
        umo = str(getattr(event, "unified_msg_origin", "") or "").strip()
    except Exception as e:          # noqa: BLE001
        if log:
            log(f"取 unified_msg_origin 失败: {e}")
        umo = ""
    return {"umo": umo, "sender_id": call("get_sender_id"), "platform_id": call("get_platform_id")}


def hit(event, whitelist: list[str], log=None) -> tuple[bool, str, dict]:
    """返回 (是否放行, 原因, 身份)。**空名单 = 放行（不限制）**。"""
    ident = identity(event, log)
    if not whitelist:
        return True, "名单为空（不限制）", ident
    if ident["umo"] and ident["umo"] in whitelist:
        return True, f"命中会话 UMO：{ident['umo']}", ident
    if ident["sender_id"] and ident["sender_id"] in whitelist:
        return True, f"命中 QQ：{ident['sender_id']}", ident
    return False, "不在白名单", ident


def access_record(allowed: bool, reason: str, ident: dict, now: float | None = None) -> dict:
    """最近一次"谁被放行/被挡"，给页面与诊断看。"""
    return {
        "at": time.time() if now is None else now,
        "allowed": bool(allowed),
        "reason": reason,
        "umo": ident.get("umo", ""),
        "sender_id": ident.get("sender_id", ""),
        "platform_id": ident.get("platform_id", ""),
    }
