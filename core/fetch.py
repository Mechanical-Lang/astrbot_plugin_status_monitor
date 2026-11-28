"""采集端 HTTP 拉取。

只做"发一次 GET、解析 JSON、失败返回 None"，不认识插件状态；
落状态、判失联都在调用方（`main.py` / `core.state`）。
"""

from __future__ import annotations

import json
import urllib.request

from .constants import FETCH_TIMEOUT


def fetch_once(url: str, timeout: float = FETCH_TIMEOUT, log=None) -> dict | None:
    """同步拉一次快照。失败（连不上 / 超时 / 非 JSON）返回 None，不抛异常。"""
    try:
        req = urllib.request.Request(url, method="GET")
        req.add_header("Cache-Control", "no-cache")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as e:      # noqa: BLE001  网络错误一律按"这次没拿到"处理
        if log:
            log(f"拉取失败（按失联计时）: {e}")
        return None
