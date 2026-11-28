#!/usr/bin/env python3
"""test_logic.py —— 离线跑插件真实逻辑（不需要 AstrBot、不需要改线上）

做法：先往 sys.modules 里塞一批**假的 astrbot 模块**，再直接加载
main.py，然后用**真实游戏端数据**喂给它，
打印「当前状态 + 起点 / 候选 / 这一轮会注入什么 / 心跳与短路」的实际结果。

v4.0.2 起：候选是「此刻还在生效的状态」，不再是历史事件队列 —— 本脚本同步改版。

用法：
    python test_logic.py [http://192.168.1.10:5000/status]

（带断言的回归测试在 test_state_injection.py，改代码后先跑那个。）
"""

import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True   # 避免在插件目录留下 __pycache__
import time
import types
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN_PY = os.path.join(HERE, "..", "main.py")


# ---------------------------------------------------------------- 假 astrbot
def install_fake_astrbot():
    def _deco(*a, **k):
        def wrapper(fn):
            return fn
        return wrapper

    class _Filter:
        on_llm_request = staticmethod(_deco)
        on_astrbot_loaded = staticmethod(_deco)
        command = staticmethod(_deco)

    class _Star:
        def __init__(self, context=None, *a, **k):
            self.context = context

    class _Cfg(dict):
        def save_config(self, *a, **k):
            pass

    class _Logger:
        def info(self, *a): print("[INFO]", *a)
        def warning(self, *a): print("[WARN]", *a)
        def debug(self, *a): pass
        def error(self, *a): print("[ERR]", *a)

    def _json_response(payload=None, **k):
        return payload

    def _error_response(msg, **k):
        return {"error": msg}

    mods = {
        "astrbot": types.ModuleType("astrbot"),
        "astrbot.api": types.ModuleType("astrbot.api"),
        "astrbot.api.event": types.ModuleType("astrbot.api.event"),
        "astrbot.api.provider": types.ModuleType("astrbot.api.provider"),
        "astrbot.api.star": types.ModuleType("astrbot.api.star"),
        "astrbot.api.web": types.ModuleType("astrbot.api.web"),
    }
    mods["astrbot.api"].AstrBotConfig = _Cfg
    mods["astrbot.api"].logger = _Logger()
    mods["astrbot.api.event"].AstrMessageEvent = object
    mods["astrbot.api.event"].MessageEventResult = object
    mods["astrbot.api.event"].filter = _Filter()
    mods["astrbot.api.provider"].ProviderRequest = object
    mods["astrbot.api.star"].Context = object
    mods["astrbot.api.star"].Star = _Star
    mods["astrbot.api.star"].register = _deco
    mods["astrbot.api.web"].json_response = _json_response
    mods["astrbot.api.web"].error_response = _error_response
    mods["astrbot.api.web"].request = object()
    sys.modules.update(mods)


def load_plugin_class():
    """把插件目录当成一个包加载，这样 main.py 里的相对导入（from .core import …）才成立。

    生产环境 AstrBot 是 `data.plugins.<目录>.main` 的包路径导入，行为与这里一致；
    直接按文件路径加载（spec_from_file_location）会让相对导入失败。
    """
    import importlib

    plugin_dir = os.path.dirname(os.path.abspath(MAIN_PY))
    pkg_name = "sm_plugin"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [plugin_dir]
        pkg.__file__ = os.path.join(plugin_dir, "__init__.py")
        sys.modules[pkg_name] = pkg
    importlib.invalidate_caches()
    mod = importlib.import_module(pkg_name + ".main")
    return mod.StatusMonitorPlugin, mod


def make_plugin(cls, cfg: dict):
    """走真实的 __init__（没有事件循环时它会自己 defer 掉 poller）。"""
    return cls(None, cfg)


class FakeEvent:
    """最小事件桩：够白名单判定与 _inject 用。

    对应 AstrBot 4.29.0 真实 `AstrMessageEvent` 上的公开 API：
      · `unified_msg_origin` property → "平台实例id:消息类型:会话id"（如 my_bot:FriendMessage:100000000）
      · `get_sender_id()` / `get_platform_id()` / `get_message_type()`
    """

    def __init__(self, umo="", sender="", platform_id="", message_type="FriendMessage"):
        self.unified_msg_origin = umo
        self._sender = sender
        self._platform_id = platform_id
        self._message_type = message_type

    def get_sender_id(self):
        return self._sender

    def get_platform_id(self):
        return self._platform_id

    def get_platform_name(self):
        return "aiocqhttp"

    def get_message_type(self):
        return type("_MT", (), {"value": self._message_type})()


class FakeReq:
    """ProviderRequest 的最小替身：真实的 _inject 只写 `req.prompt`。"""

    def __init__(self, prompt="你好"):
        self.prompt = prompt


def run_inject(p, event):
    """同步跑一次**真实的 `_inject`**（白名单闸门 + compose(consume=True) 都在里面）。"""
    import asyncio

    req = FakeReq()
    asyncio.run(p._inject(event, req))
    return req.prompt


class FakeResp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def feed(p, payload):
    urllib.request.urlopen = lambda req, timeout=3: FakeResp(payload)
    p._poll_once(p._cfg["game_pc_url"])


def refuse(p):
    def _fn(*a, **k):
        raise ConnectionRefusedError("游戏端没开")
    urllib.request.urlopen = _fn
    p._poll_once(p._cfg["game_pc_url"])


def fetch(url):
    req = urllib.request.Request(url, method="GET")
    req.add_header("Cache-Control", "no-cache")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def show(title):
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def main():
    install_fake_astrbot()
    cls, mod = load_plugin_class()

    base = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.1.10:5000/status"
    cfg = {
        "game_pc_url": base,
        "fetch_interval": 10,
        "max_events": 3,
        "max_item_chars": 80,
        "max_total_chars": 200,
        "offline_timeout": 30,
        "offline_status": "关机",
        "inject_refresh_min": 30,
        "skip_titles": ["任务切换", "系统托盘溢出窗口。", "的跳转列表", "Program Manager", "explorer", "msedge", "QQ", "KOOK", "Taskmgr"],
    }
    p = make_plugin(cls, cfg)

    show("1) 纯函数单测")
    print("   取名规则：")
    for title, proc in [
        ("直至永恒-v0.4.4", "java"),
        ("PotPlayer", "PotPlayerMini64"),
        ("", "explorer"),
        ("黑暗卷轴 (Dark Scroll) - 诡厄巫法 (Goety) - MC百科|最大的Minecraft中文MOD百科 和另外 6 个页面 - 个人 - Microsoft Edge", "msedge"),
    ]:
        print(f"     proc={proc:<18} 标题={title[:24]:<26} → {cls._app_name(proc, title)}")

    print("\n   窗口标注：")
    for ev in ({"window": "fullscreen"}, {"window": "maximized"}, {"window": "windowed"}):
        print(f"     {ev} → '{cls._window_label(ev)}'")

    print("\n   截断：" + cls._clip("x" * 100, 20))

    print("\n   标题清洗（线上真实出现过的标题）：")
    for t in [
        "助手管理面板 和另外 6 个页面 - 个人 - Microsoft Edge",
        "AstrBot 记忆库注入问题排查 — DeepSeek Harness - 个人 - Microsoft Edge",
        "直至永恒-v0.4.4",
    ]:
        cleaned = cls._clean_title(t)
        print(f"     {t[:52]:<54} → {cleaned}")

    print("\n   跳过匹配（关键词命中标题或进程名都算跳过）：")
    for title, proc, skip in [
        ("任务管理器", "Taskmgr", "Taskmgr"),
        ("Plain Craft Launcher", "Plain Craft Launcher 2", "Plain Craft Launcher 2"),
        ("黑暗卷轴 - MC百科", "msedge", "MC百科"),
        ("直至永恒-v0.4.4", "java", "任务切换"),
    ]:
        p._cfg["skip_titles"] = [skip]
        print(f"     proc={proc:<26} 关键词={skip:<24} → {'跳过' if p._is_skipped(title, proc) else '不跳'}")
    p._cfg["skip_titles"] = cfg["skip_titles"]

    # ---------------------------------------------------------------- 真实数据
    show("2) 真实快照 → 当前状态 + 起点 + 候选")
    try:
        real = fetch(base)
        print(f"   已拉到游戏端真实快照（ts={real.get('ts')}, 前台={((real.get('foreground') or {}).get('proc'))}）")
    except Exception as e:
        print(f"   ⚠️ 拉不到真实数据（{e}），改用内置样例")
        real = {
            "online": True,
            "ts": int(time.time()),
            "foreground": {"proc": "msedge", "title": "黑暗卷轴 - MC百科", "window": "maximized"},
            "apps": [{"proc": "java", "title": "直至永恒-v0.4.4"}],
            "media": [{"app": "汽水音乐", "title": "鸳鸯债", "artist": "SC", "status": "Playing"}],
            "display_state": "on",
            "manual_lock": "",
        }
    feed(p, real)

    print("\n   当前状态（含起点）：")
    print(f"     前台行: {p.state.fg_proc or '(无可报前台)'}"
          + (f"  自 {p._hhmm(int(p.state.fg_since))} 起" if p.state.fg_since else ""))
    for key, since in p.state.media_since.items():
        print(f"     媒体行: {key}  自 {p._hhmm(int(since))} 起")

    print("\n   候选（抢 %d 个名额）：" % cfg["max_events"])
    for tier, ts, tx, _key in p.build_candidates():
        print(f"     档{tier}  起点 {p._hhmm(int(ts))}  {tx}")

    preview = p.compose(consume=False)
    print("\n   ▶ 这一轮会注入：")
    for line in (preview or "(无)").splitlines():
        print("     " + line)

    # ---------------------------------------------------------------- 去重/心跳
    show("3) 去重 + 心跳（注入刷新时间 = %d 分钟；0 = 永不重复）" % p._refresh_min())
    first = p.compose(consume=True)
    print(f"   第 1 次注入：{'有内容' if first else '(空)'}")
    print(f"   紧接着第 2 次：{p.compose(consume=True) or '(空 —— 内容没变，不重复)'}")
    p.state.last_inject_at = time.time() - (p._refresh_min() * 60 + 60)
    print(f"   假装过了 {p._refresh_min() + 1} 分钟再注入：{p.compose(consume=True) or '(空)'}")
    print("   （设 inject_refresh_min=0 时，这里会一直是空的）")

    # ---------------------------------------------------------------- 跳过名单
    show("4) 跳过名单：切到被跳过的窗口，前台行不变（「上班玩手机要说在上班」）")
    game = {"proc": "GameX", "title": "GameX", "window": "fullscreen"}
    qq = {"proc": "QQ", "title": "QQ", "window": "windowed"}
    p2 = make_plugin(cls, cfg)
    feed(p2, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [], "display_state": "on", "manual_lock": ""})
    since = p2.state.fg_since
    print(f"   游戏在前台 → 前台行 = {p2._app_name(p2.state.fg_proc, p2.state.fg_title)}"
          f"（自 {p2._hhmm(int(since))} 起）")
    feed(p2, {"online": True, "ts": int(time.time()), "foreground": qq, "apps": [game, qq],
              "media": [], "display_state": "on", "manual_lock": ""})
    print(f"   切到 QQ 后 → 前台行 = {p2._app_name(p2.state.fg_proc, p2.state.fg_title)}"
          f"（自 {p2._hhmm(int(p2.state.fg_since))} 起，起点{'没变 ✅' if p2.state.fg_since == since else '变了 ❌'}）")
    pot = {"proc": "PotPlayerMini64", "title": "PotPlayer", "window": "fullscreen"}
    feed(p2, {"online": True, "ts": int(time.time()), "foreground": pot, "apps": [pot, qq],
              "media": [], "display_state": "on", "manual_lock": ""})
    print(f"   切到 PotPlayer（可报）→ 前台行换成 {p2._app_name(p2.state.fg_proc, p2.state.fg_title)}"
          f"（起点刷新为 {p2._hhmm(int(p2.state.fg_since))}）")

    # ---------------------------------------------------------------- 媒体
    show("5) 媒体：行首是起点；暂停/继续不重置起点")
    p3 = make_plugin(cls, cfg)
    song = {"app": "汽水音乐", "title": "鸳鸯债", "artist": "SC", "status": "Playing"}
    feed(p3, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [song], "display_state": "on", "manual_lock": ""})
    print("   " + (p3.compose(consume=False) or "(空)").replace("\n", "\n   "))
    p3.state.force_inject = True
    paused = dict(song, status="Paused")
    feed(p3, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [paused], "display_state": "on", "manual_lock": ""})
    print("   ↓ 按了暂停（起点时间应该没变，行尾变『暂停』）")
    print("   " + (p3.compose(consume=False) or "(空)").replace("\n", "\n   "))

    # ---------------------------------------------------------------- 短路
    show("6) 短路独占：熄屏 / 锁定 / 失联")
    p4 = make_plugin(cls, cfg)
    feed(p4, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [], "display_state": "off", "manual_lock": ""})
    print("   熄屏 → " + repr(p4.compose(consume=True)) + "   （再问一次：" + repr(p4.compose(consume=True)) + "）")
    feed(p4, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [], "display_state": "on", "manual_lock": "我在写代码"})
    print("   锁定 → " + repr(p4.compose(consume=True)))
    p5 = make_plugin(cls, cfg)
    feed(p5, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [], "display_state": "on", "manual_lock": ""})
    print("   正常 → " + repr(p5.compose(consume=True)))
    p5.state.last_contact = time.time() - 120
    refuse(p5)
    print("   失联 → " + repr(p5.compose(consume=True)))
    feed(p5, {"online": True, "ts": int(time.time()), "foreground": game, "apps": [game],
              "media": [], "display_state": "on", "manual_lock": ""})
    print("   恢复 → " + repr(p5.compose(consume=True)) + "   （内容相同也强制再注入一次）")

    show("7) 关掉的应用不会留在注入里（v4.0.1 的 bug 已消除）")
    p6 = make_plugin(cls, cfg)
    feed(p6, {"online": True, "ts": int(time.time()), "foreground": pot, "apps": [pot],
              "media": [], "display_state": "on", "manual_lock": ""})
    print("   PotPlayer 在前台 → " + repr(p6.compose(consume=True)))
    feed(p6, {"online": True, "ts": int(time.time()),
              "foreground": {"proc": "explorer", "title": "D:\\x", "window": "windowed"},
              "apps": [{"proc": "explorer", "title": "D:\\x"}],
              "media": [], "display_state": "on", "manual_lock": ""})
    p6.state.force_inject = False
    p6.state.last_inject_at = time.time()
    print("   PotPlayer 关掉、前台变成 explorer（被跳过）→ " + repr(p6.compose(consume=True))
          + "   （注入里不再有 PotPlayer）")

    print()
    print("✅ 插件真实逻辑离线跑通（断言版回归见 test_state_injection.py）")


if __name__ == "__main__":
    main()
