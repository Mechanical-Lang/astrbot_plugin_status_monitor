"""常量：插件标识、版本、档位、默认值。

这里是全插件唯一定义这些值的地方；`main.py` 只 import，不重复写。
"""

PLUGIN_NAME = "astrbot_plugin_status_monitor"
PLUGIN_VERSION = "4.2.2"

# 候选分档（数字越小越优先）
#   · 熄屏 / 失联 / 锁定 → **不参与抢名额**，走短路独占（见 compose）
#   · 亮屏 = "电脑在用"，信息量最低 → 放最后
TIER_APP = 1              # 当前前台状态
TIER_MEDIA_PLAYING = 2    # 正在播放
TIER_MEDIA_PAUSED = 3     # 暂停的媒体
TIER_DISPLAY_ON = 4       # 显示器亮起（最低）

# 窗口标题里的噪音（默认值，用户可在页面/配置里改）
DEFAULT_SKIP = ["任务切换", "系统托盘溢出窗口。", "的跳转列表", "Program Manager"]

# 标题短于这个长度就直接当"名字"用（例如游戏名），否则用「进程名：标题」
SHORT_TITLE_LEN = 20
LONG_TITLE_KEEP = 40

# 「注入刷新时间」默认值（分钟）：相同内容隔多久重新注入一次；0 = 永不重复
DEFAULT_REFRESH_MIN = 30

# 拉取超时（秒）：采集端在同一内网，3 秒足够；超时按一次失败计
FETCH_TIMEOUT = 3.0
