"""状态监控 · 业务内核。

约定：**core 不 import AstrBot**。它只认 dict 快照、配置映射与时间，
所以 `tools/` 下的离线测试可以直接跑真实逻辑，不需要装 AstrBot。

分层：
    constants   常量（插件名/版本/档位/默认值）
    text        纯文本与窗口字段处理
    state       状态机：快照 → 当前状态 + 起点（含失联）
    runtime     配置读取 + 状态持有（core 的唯一入口对象）
    fetch       采集端 HTTP 拉取（只负责"拿到 dict 或 None"）
    whitelist   白名单解析 / 身份 / 精确匹配
    compose     候选 → 名额 → 去重/心跳 → 注入文本
    overview    页面 `/overview` 的 JSON 视图
    diagnostics `/statustest` 的诊断文本
"""
