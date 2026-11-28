"""Status Monitor v4.2.0 —— 装配层。

这个文件只做四件事：
1. 按 AstrBot 的约定注册生命周期、命令、LLM 钩子与页面后端；
2. 起一个后台轮询任务，把拉到的快照交给 `core.state`；
3. 把"判断"委派给 `core`（状态机 / 组装 / 白名单 / 视图 / 诊断），本文件不放业务算法；
4. 维护配置与状态的同步（保存跳过名单）。

业务逻辑全部在 `core/` 下，且 core **不 import AstrBot**，因此可以离线单测。
设计取舍见 `docs/DESIGN.md`，接口契约见 `docs/api.md`。

数据流：
    采集端 HTTP ──fetch──▶ snapshot ──state──▶ 当前状态+起点 ──compose──▶ 注入文本
                                            └──overview──▶ 页面
"""

from __future__ import annotations

import asyncio
import time

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, register
from astrbot.api.web import error_response, json_response, request

from .core import compose as core_compose
from .core import diagnostics, overview, text as core_text
from .core import whitelist as core_whitelist
from .core.constants import PLUGIN_NAME, PLUGIN_VERSION
from .core.fetch import fetch_once
from .core.runtime import Runtime


def _info(msg: str) -> None:
    logger.info(f"[StatusMonitor] {msg}")


def _debug(msg: str) -> None:
    logger.debug(f"[StatusMonitor] {msg}")


@register(
    PLUGIN_NAME,
    "Mechanical_Lang",
    "从游戏电脑获取事实状态并注入对话；带 WebUI 可视化页面，可勾选跳过哪些窗口。",
    PLUGIN_VERSION,
)
class StatusMonitorPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self._cfg = config
        # 配置 + 状态只在 Runtime 里存一份；core 的函数都围着它转
        self.rt = Runtime(cfg=config)
        self.state = self.rt.state
        self._poller: asyncio.Task | None = None

        self._register_web_apis()
        logger.info(
            f"[StatusMonitor] v{PLUGIN_VERSION} loaded — url={self.rt.url}, "
            f"fetch={self.rt.fetch_interval}s, refresh={self.rt.refresh_min}min, "
            f"whitelist={len(self.rt.whitelist) or '空(不限制)'}"
        )
        self._start_poller()

    # ==================================================================
    # 生命周期 / 后台拉取
    # ==================================================================
    def _start_poller(self) -> None:
        if self._poller is not None and not self._poller.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._poller = loop.create_task(self._poller_main())
            logger.info("[StatusMonitor] poller scheduled")
        except RuntimeError:
            # __init__ 时事件循环可能还没就绪；on_astrbot_loaded 会再叫一次
            logger.info("[StatusMonitor] poller deferred (no running loop yet)")

    @filter.on_astrbot_loaded()
    async def _on_loaded(self):
        """兜底：__init__ 时事件循环可能还没就绪（该钩子调用时不传参数）。"""
        self._start_poller()

    async def _poller_main(self) -> None:
        await asyncio.sleep(1.5)
        try:
            while True:
                if self.rt.url:
                    try:
                        await asyncio.to_thread(self._poll_once, self.rt.url)
                    except Exception as e:      # noqa: BLE001  轮询任务不能因为一次异常退出
                        logger.warning(f"[StatusMonitor] 拉取异常: {e}")
                await asyncio.sleep(self.rt.fetch_interval)
        except asyncio.CancelledError:
            logger.info("[StatusMonitor] poller stopped")

    def _poll_once(self, url: str) -> None:
        """同步拉取一次（由 to_thread 调用，绝不阻塞事件循环）。"""
        data = fetch_once(url, log=_debug)
        now = time.time()
        st = self.state

        if not data or data.get("online") is False:
            st.handle_offline(now, self.rt.offline_timeout, log=_info)
            return

        st.mark_recovered(log=_info)
        st.last_contact = now
        st.snapshot = data
        st.update(data, now, is_skipped=self.rt.is_skipped, log=_info)

        fg = data.get("foreground") or {}
        for app in data.get("apps") or []:
            st.note_seen(app, now)
        if fg.get("proc"):
            st.note_seen(fg, now)

    # ==================================================================
    # 薄封装（命令与页面都按这些名字取配置/白名单/文本）
    # ==================================================================
    # 文本工具：实现全在 core.text，这里只保留旧调用名（测试与外部脚本还在用）
    _clean_title = staticmethod(core_text.clean_title)
    _clip = staticmethod(core_text.clip)
    _hhmm = staticmethod(core_text.hhmm)
    _window_label = staticmethod(core_text.window_label)
    _window_word = staticmethod(core_text.window_word)
    _media_start_key = staticmethod(core_text.media_start_key)
    _app_name = staticmethod(core_text.app_name)

    def _skip_list(self) -> list[str]:
        return self.rt.skip_list

    def _is_skipped(self, title: str, proc: str) -> bool:
        return self.rt.is_skipped(title, proc)

    def _refresh_min(self) -> int:
        return self.rt.refresh_min

    def _offline_status(self) -> str:
        return self.rt.offline_status

    def _is_offline(self) -> bool:
        return self.rt.is_offline()

    def _whitelist(self) -> list[str]:
        return core_whitelist.parse_whitelist(self._cfg.get("whitelist"))

    def _identity(self, event) -> dict:
        return core_whitelist.identity(event, log=_debug)

    def _whitelist_hit(self, event) -> tuple[bool, str, dict]:
        return core_whitelist.hit(event, self._whitelist(), log=_debug)

    def _note_access(self, allowed: bool, reason: str, ident: dict) -> None:
        self.state.last_access = core_whitelist.access_record(allowed, reason, ident)

    def build_candidates(self) -> list[tuple[int, int, str, str]]:
        return core_compose.build_candidates(self.rt)

    def compose(self, consume: bool) -> str:
        return core_compose.compose(self.rt, consume, log=_info)

    # ==================================================================
    # 注入
    # ==================================================================
    @filter.on_llm_request(priority=50)
    async def _inject(self, event: AstrMessageEvent, req: ProviderRequest):
        try:
            # ★★ 白名单闸门必须在 compose(consume=True) 之前 ★★
            #     compose(consume=True) 会消费状态（写 last_inject_at、清 force_inject、
            #     清"熄屏/失联/锁定"的一次性标志）。先 compose 再判白名单的话，
            #     被挡下的那条消息就会把这次注入**吃掉**，白名单里的人反而拿不到。
            allowed, reason, ident = self._whitelist_hit(event)
            self._note_access(allowed, reason, ident)
            if not allowed:
                logger.debug(
                    f"[StatusMonitor] 跳过注入（{reason}）："
                    f"umo={ident['umo'] or '?'} sender={ident['sender_id'] or '?'}"
                )
                return

            text = self.compose(consume=True)
            if not text:
                return
            raw = req.prompt if isinstance(req.prompt, str) else ""
            req.prompt = f"{raw}\n{text}" if raw.strip() else text
            logger.info(f"[StatusMonitor] 💉 注入 → {' / '.join(text.splitlines())}")
        except Exception as e:      # noqa: BLE001  注入失败不能影响正常对话
            logger.warning(f"[StatusMonitor] 注入失败（已忽略）: {e}")

    # ==================================================================
    # /statustest
    # ==================================================================
    @filter.command("statustest")
    async def cmd_statustest(self, event: AstrMessageEvent):
        # ★ 白名单外的会话**不给看诊断内容**：诊断里有"这一轮会注入什么"，等于泄露活动。
        #   只回身份 + 怎么加白，正好让当事人把自己的 QQ/UMO 发过来。
        allowed, reason, ident = self._whitelist_hit(event)
        if not allowed:
            logger.info(
                f"[StatusMonitor] /statustest 被白名单挡下：umo={ident['umo'] or '?'} "
                f"sender={ident['sender_id'] or '?'}"
            )
            event.set_result(MessageEventResult().message(
                "🚪 当前会话不在状态白名单内，诊断内容已隐藏。\n"
                f"你的身份：QQ = {ident['sender_id'] or '(取不到)'}　UMO = {ident['umo'] or '(取不到)'}\n"
                "把上面任一项加进插件配置的 `whitelist` 即可放行"
                "（QQ 号 = 这个人的任何会话都放行；UMO = 只放行这一个会话）。"
            ))
            return
        event.set_result(MessageEventResult().message(
            diagnostics.render(self.rt, PLUGIN_VERSION, ident, reason)
        ))

    # ==================================================================
    # WebUI 页面后端
    # ==================================================================
    def _register_web_apis(self) -> None:
        try:
            register_api = self.context.register_web_api
        except AttributeError:
            logger.warning("[StatusMonitor] 当前 AstrBot 不支持 register_web_api，页面不可用")
            return
        register_api(f"/{PLUGIN_NAME}/overview", self.api_overview, ["GET"], "状态总览")
        register_api(f"/{PLUGIN_NAME}/skip", self.api_save_skip, ["POST"], "保存跳过名单")
        register_api(f"/{PLUGIN_NAME}/refresh", self.api_refresh, ["POST"], "立即拉取一次")
        logger.info("[StatusMonitor] WebUI 页面 API 已注册")

    def _overview(self) -> dict:
        return overview.build_overview(self.rt, core_compose.compose)

    async def api_overview(self):
        return json_response(self._overview())

    async def api_save_skip(self):
        payload = await request.json(default={})
        skip = payload.get("skip")
        if not isinstance(skip, list):
            return error_response("skip 必须是数组")
        cleaned = [str(x).strip() for x in skip if str(x).strip()]
        self._cfg["skip_titles"] = cleaned
        try:
            if hasattr(self._cfg, "save_config"):
                self._cfg.save_config()
            elif hasattr(self._cfg, "save_config_async"):
                await self._cfg.save_config_async()
        except Exception as e:      # noqa: BLE001  保存失败要回给页面，不能静默
            logger.warning(f"[StatusMonitor] 保存跳过名单失败: {e}")
            return error_response(f"保存失败: {e}")
        logger.info(f"[StatusMonitor] 跳过名单已更新: {cleaned}")
        return json_response({"saved": True, "skip": cleaned})

    async def api_refresh(self):
        if not self.rt.url:
            return error_response("game_pc_url 为空")
        try:
            await asyncio.to_thread(self._poll_once, self.rt.url)
        except Exception as e:      # noqa: BLE001  失败原因要回给页面
            return error_response(f"拉取失败: {e}")
        return json_response(self._overview())

    async def terminate(self):
        try:
            if self._poller is not None:
                self._poller.cancel()
        except Exception as e:      # noqa: BLE001  退出路径不能抛
            logger.debug(f"[StatusMonitor] 停止轮询任务失败: {e}")
        logger.info("[StatusMonitor] terminated")
