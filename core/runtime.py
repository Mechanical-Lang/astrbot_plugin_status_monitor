"""运行上下文：把"配置读出来"这件事收在一处。

`Runtime` 只依赖一个 MutableMapping（AstrBotConfig 就是 dict 子类），
不认识 AstrBot、不认识插件对象，因此 core 下的逻辑都能离线测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .constants import DEFAULT_REFRESH_MIN, FETCH_TIMEOUT
from .text import is_skipped, parse_skip_list
from .state import MonitorState
from .whitelist import parse_whitelist


def _as_int(value, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


@dataclass
class Runtime:
    """插件运行期需要的全部"配置 + 状态"。"""

    cfg: dict = field(default_factory=dict)
    state: MonitorState = field(default_factory=MonitorState)

    # ---- 配置读取（全部带兜底，坏值不抛异常）----
    @property
    def url(self) -> str:
        return str(self.cfg.get("game_pc_url", "") or "").strip()

    @property
    def fetch_interval(self) -> int:
        return _as_int(self.cfg.get("fetch_interval", 10), 10, minimum=2)

    @property
    def refresh_min(self) -> int:
        return _as_int(self.cfg.get("inject_refresh_min", DEFAULT_REFRESH_MIN), DEFAULT_REFRESH_MIN)

    @property
    def offline_timeout(self) -> int:
        return _as_int(self.cfg.get("offline_timeout", 30), 30, minimum=1)

    @property
    def offline_status(self) -> str:
        return str(self.cfg.get("offline_status", "关机") or "关机")

    @property
    def max_events(self) -> int:
        return _as_int(self.cfg.get("max_events", 3), 3, minimum=1)

    @property
    def max_item_chars(self) -> int:
        return _as_int(self.cfg.get("max_item_chars", 80), 80, minimum=10)

    @property
    def max_total_chars(self) -> int:
        return _as_int(self.cfg.get("max_total_chars", 200), 200, minimum=20)

    @property
    def skip_list(self) -> list[str]:
        return parse_skip_list(self.cfg.get("skip_titles"))

    @property
    def whitelist(self) -> list[str]:
        return parse_whitelist(self.cfg.get("whitelist"))

    def is_skipped(self, title: str, proc: str) -> bool:
        return is_skipped(title, proc, self.skip_list)

    def is_offline(self, now: float | None = None) -> bool:
        return self.state.is_offline(self.offline_timeout, now)

    @property
    def fetch_timeout(self) -> float:
        return FETCH_TIMEOUT
