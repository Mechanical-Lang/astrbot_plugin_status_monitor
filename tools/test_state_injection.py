#!/usr/bin/env python3
"""test_state_injection.py —— v4.0.2「当前状态 + 起点」的断言回归

覆盖 2026-10-14 与用户定稿的全部规则：

 1. 起点 = 插件第一次读到该状态的时刻；同状态再拉取，起点不变
 2. 跳过名单里的窗口（QQ/KOOK/explorer…）**既不顶替也不清空**前台行
 3. 切到另一个"可报"应用 → 前台行换成它、起点=切换时刻
 4. 媒体行带起点；**暂停/继续不重置起点**（只改行尾）
 5. 换歌 → 媒体行起点变成新歌起点
 6. 内容没变 → 不重复注入
 7. 超过「注入刷新时间」（inject_refresh_min）→ 心跳刷新一次
 8. inject_refresh_min=0 → 相同内容永不重复
 9. **失联 → 恢复后即使内容相同也强制注入一次**
10. 熄屏独占一行；亮屏 → 重新注入 + 前台起点刷新
11. 冷启动后第一次注入必须发生（哪怕内容"相同"）

v4.1.0（2026-10-16）追加聊天侧白名单（场景 14–18）：

14. **空名单 = 不限制**（旧行为一字不改）
15. 名单填 **QQ** → 此人任意会话都放行，别人挡下
16. 名单填 **UMO** → 只放行那一个会话（同一个人的另一个会话也不行）
17. ★ **被挡下的消息不消费状态** —— 陌生人先说话，白名单里的人仍然拿得到
    "熄屏"这种只报一次的短路行（这是加白名单最容易踩的坑）
18. 名单容错（写成逗号串 / 混空项 / None）+ 匹配是精确的（`123` 不放过 `1234`）

跑法：python plugin/tools/test_state_injection.py
"""

import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import test_logic  # noqa: E402  复用"假 astrbot"桩

FAILED = []
PLUGIN = None       # 加载出来的插件类


def check(label, ok, extra=""):
    print(("  [OK]   " if ok else "  [FAIL] ") + label + (f"   {extra}" if extra else ""))
    if not ok:
        FAILED.append(label)


# ---------------------------------------------------------------- 造数据
def snap(ts=None, fg=None, media=None, display="on", lock="", apps=None):
    ts = int(ts if ts is not None else time.time())
    payload = {
        "online": True,
        "ts": ts,
        "cursor": 0,
        "foreground": fg or {},
        "apps": apps if apps is not None else ([fg] if fg else []),
        "media": media or [],
        "input_idle_sec": 0,
        "manual_lock": lock,
        "display_state": display,
        "app_version": "v4.0.4",
    }
    return payload


class FakeResp:
    def __init__(self, payload):
        import json
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def serve(payload):
    def _fn(req, timeout=3):
        return FakeResp(payload)
    return _fn


def refuse(*a, **k):
    raise ConnectionRefusedError("游戏端没开")


def new_plugin(cfg_extra=None):
    cfg = {
        "game_pc_url": "http://127.0.0.1:1/status",
        "fetch_interval": 10,
        "max_events": 3,
        "max_item_chars": 80,
        "max_total_chars": 200,
        "offline_timeout": 30,
        "offline_status": "电脑关机中",
        "inject_refresh_min": 30,
        "skip_titles": ["QQ", "KOOK", "explorer", "msedge", "Taskmgr", "Program Manager"],
    }
    if cfg_extra:
        cfg.update(cfg_extra)
    # 用真实的 __init__：顺便验证初始化不会崩（没有事件循环 → poller deferred）
    return PLUGIN(None, cfg)


def poll(p, payload):
    """喂一份快照（走真实的 _poll_once）。payload=None 表示拉取失败。"""
    urllib.request.urlopen = refuse if payload is None else serve(payload)
    p._poll_once(p._cfg["game_pc_url"])


GAME = {"proc": "GameX", "title": "GameX", "window": "fullscreen"}
QQ = {"proc": "QQ", "title": "QQ", "window": "windowed"}
POT = {"proc": "PotPlayerMini64", "title": "PotPlayer", "window": "fullscreen"}

# 白名单场景用的事件（形态取自线上：平台实例 my_bot / 类型 aiocqhttp）
EV_OWN = test_logic.FakeEvent(
    umo="my_bot:FriendMessage:100000000", sender="100000000", platform_id="my_bot"
)
EV_OTHER = test_logic.FakeEvent(
    umo="my_bot:GroupMessage:888888", sender="999999", platform_id="my_bot"
)


def main():
    global PLUGIN
    test_logic.install_fake_astrbot()
    PLUGIN, _mod = test_logic.load_plugin_class()

    # ---------------------------------------------------------------- 1
    print("=" * 74)
    print("1) 起点 = 插件第一次读到的时刻；同状态再拉，起点不变")
    print("=" * 74)
    p = new_plugin()
    ss = int(time.time())
    poll(p, snap(ts=ss, fg=GAME))
    since1 = p.state.fg_since
    text1 = p.compose(consume=False)
    check("前台行带起点，且起点≈现在", p._hhmm(int(since1)) in text1 and text1.startswith("【状态】"),
          f"-> {text1!r}")
    check("前台行含应用与窗口形态", "GameX" in text1 and "全屏" in text1, f"-> {text1!r}")
    time.sleep(0.2)
    poll(p, snap(ts=ss + 10, fg=GAME))
    check("同状态再拉：起点不变", p.state.fg_since == since1)
    check("同状态再拉：文本不变", p.compose(consume=False) == text1)

    # ---------------------------------------------------------------- 2
    print()
    print("=" * 74)
    print("2) 跳过名单里的窗口（QQ）既不顶替前台行、也不清空它")
    print("=" * 74)
    poll(p, snap(fg=QQ, apps=[GAME, QQ]))
    check("切 QQ 后前台账仍是 GameX", p.state.fg_proc == "GameX", f"proc={p.state.fg_proc}")
    check("切 QQ 后起点没变", p.state.fg_since == since1)
    check("切 QQ 后注入内容不变", p.compose(consume=False) == text1)

    # ---------------------------------------------------------------- 3
    print()
    print("=" * 74)
    print("3) 切到另一个「可报」应用 → 前台行换成它、起点 = 切换时刻")
    print("=" * 74)
    t_before = time.time()
    poll(p, snap(fg=POT, apps=[POT, QQ]))
    check("前台账换成 PotPlayer", p.state.fg_proc == "PotPlayerMini64", f"proc={p.state.fg_proc}")
    check("起点刷新为切换时刻", p.state.fg_since >= t_before, f"since={p.state.fg_since:.1f} >= {t_before:.1f}")
    text3 = p.compose(consume=False)
    check("注入内容换成 PotPlayer", "PotPlayer" in text3 and "GameX" not in text3, f"-> {text3!r}")

    # ---------------------------------------------------------------- 4
    print()
    print("=" * 74)
    print("4) 媒体行带起点；暂停/继续不重置起点")
    print("=" * 74)
    p4 = new_plugin()
    song = {"app": "SodaMusic", "title": "鸳鸯债", "artist": "SC", "status": "Playing"}
    poll(p4, snap(fg=GAME, media=[song]))
    m_since = p4.state.media_since.get("SodaMusic|鸳鸯债")
    check("媒体起点已记录", m_since is not None)
    t4 = p4.compose(consume=False)
    check("媒体行带起点 + 播放中", p4._hhmm(int(m_since)) in t4 and "鸳鸯债" in t4, f"-> {t4!r}")
    paused = dict(song, status="Paused")
    poll(p4, snap(fg=GAME, media=[paused]))
    check("暂停后起点不变", p4.state.media_since.get("SodaMusic|鸳鸯债") == m_since)
    t4b = p4.compose(consume=False)
    check("暂停后行尾变「暂停」", "暂停" in t4b and "播放中" not in t4b, f"-> {t4b!r}")
    check("暂停后起点文字不变", p4._hhmm(int(m_since)) in t4b)

    # ---------------------------------------------------------------- 5
    print()
    print("=" * 74)
    print("5) 换歌 → 媒体起点变成新歌起点")
    print("=" * 74)
    t5_before = time.time()
    song2 = {"app": "SodaMusic", "title": "我好想你", "artist": "秋成", "status": "Playing"}
    poll(p4, snap(fg=GAME, media=[song2]))
    new_since = p4.state.media_since.get("SodaMusic|我好想你")
    check("新歌起点已记录", new_since is not None and new_since >= int(t5_before))
    check("旧歌起点已清掉", "SodaMusic|鸳鸯债" not in p4.state.media_since)

    # ---------------------------------------------------------------- 6
    print()
    print("=" * 74)
    print("6) 内容没变 → 不重复注入")
    print("=" * 74)
    p6 = new_plugin()
    poll(p6, snap(fg=GAME))
    first = p6.compose(consume=True)
    check("第一次注入有内容", bool(first), f"-> {first!r}")
    second = p6.compose(consume=True)
    check("紧接着第二次不重复", second == "", f"-> {second!r}")

    # ---------------------------------------------------------------- 7
    print()
    print("=" * 74)
    print("7) 超过「注入刷新时间」→ 心跳刷新一次")
    print("=" * 74)
    p6.state.last_inject_at = time.time() - 31 * 60      # 假装上次注入是 31 分钟前
    third = p6.compose(consume=True)
    check("31 分钟后重新注入", third == first, f"-> {third!r}")
    check("再紧接着又不重复", p6.compose(consume=True) == "")

    # ---------------------------------------------------------------- 8
    print()
    print("=" * 74)
    print("8) inject_refresh_min=0 → 相同内容永不重复")
    print("=" * 74)
    p8 = new_plugin({"inject_refresh_min": 0})
    poll(p8, snap(fg=GAME))
    a = p8.compose(consume=True)
    p8.state.last_inject_at = time.time() - 999 * 60     # 放很久也不该重复
    b = p8.compose(consume=True)
    check("第一次有内容", bool(a))
    check("刷新时间为 0：永不重复", b == "", f"-> {b!r}")

    # ---------------------------------------------------------------- 9
    print()
    print("=" * 74)
    print("9) 失联 → 恢复后即使内容相同，也强制注入一次")
    print("=" * 74)
    p9 = new_plugin()
    poll(p9, snap(fg=GAME))
    before_offline = p9.compose(consume=True)
    check("失联前正常注入", bool(before_offline))
    check("紧接着不重复", p9.compose(consume=True) == "")
    p9.state.last_contact = time.time() - 120            # 假装 2 分钟没通
    poll(p9, None)
    offline_line = p9.compose(consume=True)
    check("失联时注入失联行", "失联" in offline_line, f"-> {offline_line!r}")
    poll(p9, snap(fg=GAME))                         # 恢复通信（内容与失联前相同）
    after = p9.compose(consume=True)
    check("恢复后强制重新注入（内容相同也注入）", after == before_offline, f"-> {after!r}")

    # ---------------------------------------------------------------- 10
    print()
    print("=" * 74)
    print("10) 熄屏独占一行；亮屏 → 重新注入 + 前台起点刷新")
    print("=" * 74)
    p10 = new_plugin()
    poll(p10, snap(fg=GAME))
    p10.compose(consume=True)
    old_since = p10.state.fg_since
    poll(p10, snap(fg=GAME, display="off"))
    off_line = p10.compose(consume=True)
    check("熄屏只报一行", off_line.count("\n") == 0 and "显示器熄灭" in off_line, f"-> {off_line!r}")
    check("熄屏不重复报", p10.compose(consume=True) == "")
    media = {"app": "SodaMusic", "title": "某歌", "artist": "", "status": "Playing"}
    time.sleep(0.05)          # Windows 的 time.time() 粒度约 15ms，隔一下才能看到"起点变新"
    poll(p10, snap(fg=GAME, media=[media], display="on"))
    check("亮屏后前台起点刷新", p10.state.fg_since > old_since, f"{p10.state.fg_since:.1f} > {old_since:.1f}")
    check("亮屏后强制注入", p10.compose(consume=True) != "")

    # ---------------------------------------------------------------- 11
    print()
    print("=" * 74)
    print("11) 冷启动后第一次注入必须发生")
    print("=" * 74)
    p11 = new_plugin()
    poll(p11, snap(fg=GAME))
    check("冷启动首次注入不为空", p11.compose(consume=True) != "")

    # ---------------------------------------------------------------- 12
    print()
    print("=" * 74)
    print("12) 关掉的应用不会继续被 claim（旧模型的那个 bug）")
    print("=" * 74)
    p12 = new_plugin()
    poll(p12, snap(fg=POT, apps=[POT]))
    check("先声明 PotPlayer 前台", p12.state.fg_proc == "PotPlayerMini64")
    p12.compose(consume=True)
    # PotPlayer 关掉了：前台落回 explorer（跳过名单），并且它已不在 apps 列表里
    poll(p12, snap(fg={"proc": "explorer", "title": "D:\\x - 文件资源管理器", "window": "windowed"},
                   apps=[{"proc": "explorer", "title": "", "window": "windowed"}]))
    check("关掉后前台行被清空", p12.state.fg_proc == "", f"proc={p12.state.fg_proc!r}")
    p12.state.force_inject = False          # 排除"强制注入"的干扰，只看内容
    p12.state.last_inject_at = time.time()  # 刚注入过
    again = p12.compose(consume=True)
    check("注入里不再有已关闭的应用", again == "", f"-> {again!r}")

    # ---------------------------------------------------------------- 13
    print()
    print("=" * 74)
    print("13) 应用还开着只是被切到后台 → 前台行继续保留（「在上班」）")
    print("=" * 74)
    p13 = new_plugin()
    poll(p13, snap(fg=GAME, apps=[GAME, QQ]))
    since13 = p13.state.fg_since
    time.sleep(0.05)
    # 切到 QQ：游戏仍然在 apps 里（只是不在前台）→ 前台行不该被清掉
    poll(p13, snap(fg=QQ, apps=[{"proc": "GameX", "title": "GameX", "window": "windowed"}, QQ]))
    check("前台行仍然是 GameX", p13.state.fg_proc == "GameX", f"proc={p13.state.fg_proc!r}")
    check("起点不变", p13.state.fg_since == since13)

    # ---------------------------------------------------------------- 14
    print()
    print("=" * 74)
    print("14) 白名单：空名单 = 不限制（旧行为一字不改）")
    print("=" * 74)
    p14 = new_plugin({"whitelist": []})
    poll(p14, snap(fg=GAME))
    check("空名单解析为空", p14._whitelist() == [], f"-> {p14._whitelist()!r}")
    allowed14, reason14, _i14 = p14._whitelist_hit(EV_OTHER)
    check("空名单：陌生会话也放行", allowed14 and "不限制" in reason14, f"-> {reason14}")
    out14 = test_logic.run_inject(p14, EV_OTHER)
    check("空名单：陌生会话照样注入", "【状态】" in out14, f"-> {out14!r}")

    # ---------------------------------------------------------------- 15
    print()
    print("=" * 74)
    print("15) 白名单填 QQ → 此人任意会话都放行，别人挡下")
    print("=" * 74)
    p15 = new_plugin({"whitelist": ["100000000"]})
    poll(p15, snap(fg=GAME))
    ok_a, reason_a, _ia = p15._whitelist_hit(EV_OWN)
    check("本人私聊：放行", ok_a, f"-> {reason_a}")
    ok_b, reason_b, _ib = p15._whitelist_hit(
        test_logic.FakeEvent(
            umo="my_bot:GroupMessage:888888", sender="100000000", platform_id="my_bot"
        )
    )
    check("本人在群里发言：也放行（按人不按会话）", ok_b, f"-> {reason_b}")
    ok_c, reason_c, _ic = p15._whitelist_hit(EV_OTHER)
    check("别人：挡下", not ok_c, f"-> {reason_c}")

    # ---------------------------------------------------------------- 16
    print()
    print("=" * 74)
    print("16) 白名单填 UMO → 只放行那一个会话")
    print("=" * 74)
    p16 = new_plugin({"whitelist": ["my_bot:FriendMessage:100000000"]})
    poll(p16, snap(fg=GAME))
    ok_d, _rd, _id = p16._whitelist_hit(EV_OWN)
    check("同一个会话：放行", ok_d)
    ok_e, reason_e, _ie = p16._whitelist_hit(
        test_logic.FakeEvent(
            umo="webchat:FriendMessage:100000000", sender="100000000", platform_id="webchat"
        )
    )
    check("同一个人的另一个会话：挡下（UMO 只认那一个）", not ok_e, f"-> {reason_e}")

    # ---------------------------------------------------------------- 17
    print()
    print("=" * 74)
    print("17) ★ 被挡下的消息不消费状态（否则白名单里的人会被陌生人吃掉一次注入）")
    print("=" * 74)
    p17 = new_plugin({"whitelist": ["100000000"]})
    poll(p17, snap(fg=GAME))
    first17 = test_logic.run_inject(p17, EV_OWN)
    check("白名单会话正常注入", "【状态】" in first17, f"-> {first17!r}")
    poll(p17, snap(fg=GAME, display="off"))          # 熄屏 = 只报一次的短路行
    at_before = p17.state.last_inject_at
    blocked = test_logic.run_inject(p17, EV_OTHER)
    check("陌生会话：没有注入", "【状态】" not in blocked and blocked == "你好", f"-> {blocked!r}")
    check("陌生会话：没有推进注入时间（没消费）", p17.state.last_inject_at == at_before)
    check("陌生会话：没有清掉熄屏的一次性标志", p17.state.display_off_reported is False)
    own17 = test_logic.run_inject(p17, EV_OWN)
    check("白名单会话仍然拿到那条熄屏独占行", "显示器熄灭" in own17, f"-> {own17!r}")

    # ---------------------------------------------------------------- 18
    print()
    print("=" * 74)
    print("18) 名单容错（逗号串 / 空项 / None）+ 匹配是精确的（不做子串）")
    print("=" * 74)
    p18 = new_plugin({"whitelist": " 100000000 ,  my_bot:FriendMessage:5 ，  "})
    check(
        "写成逗号串也认（去空格、去空项）",
        p18._whitelist() == ["100000000", "my_bot:FriendMessage:5"],
        f"-> {p18._whitelist()!r}",
    )
    p18b = new_plugin({"whitelist": None})
    check("None 当空名单（不限制）", p18b._whitelist() == [] and p18b._whitelist_hit(EV_OTHER)[0])
    p18c = new_plugin({"whitelist": ["my_bot:FriendMessage:100000000"]})
    poll(p18c, snap(fg=GAME))
    ok_f, _rf, _if = p18c._whitelist_hit(
        test_logic.FakeEvent(
            umo="my_bot:FriendMessage:1000000000", sender="1000000000", platform_id="my_bot"
        )
    )
    check("UMO 精确匹配：100000000 不放过 1000000000", not ok_f)
    p18d = new_plugin({"whitelist": ["123"]})
    poll(p18d, snap(fg=GAME))
    ok_g, _rg, _ig = p18d._whitelist_hit(
        test_logic.FakeEvent(umo="my_bot:FriendMessage:1234", sender="1234", platform_id="my_bot")
    )
    check("QQ 精确匹配：123 不放过 1234", not ok_g)

    print()
    if FAILED:
        print(f"[FAIL] {len(FAILED)} 项失败：")
        for f in FAILED:
            print("   - " + f)
        return 1
    print("[OK] 全部通过：当前状态 + 起点 / 跳过名单 / 白名单 / 心跳 / 强制注入 均符合定稿")
    return 0


if __name__ == "__main__":
    sys.exit(main())
