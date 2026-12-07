import asyncio
import hashlib
import json
import os
import re
import time
from contextlib import suppress

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.star.filter.command import GreedyStr

from .aramhex import AramHex
from .engine import Engine
from .game_assets import GameAssets, _patch
from .matches import DEFAULT_QUEUE, number, parse_binding
from .provider import Chachacha, ProviderError
from .report import DEFAULT_PROMPT, build_match_payload, render_prompt
from .store import Store


PLUGIN_NAME = "astrbot_plugin_aram_summary"
USAGE = (
    "海斗战报\n"
    "/海斗 绑定 昵称#数字ID [大区]，订阅当前群战报\n"
    "/海斗 状态，查看自己的绑定\n"
    "/海斗 解绑，停止监测自己的账号\n"
    "绑定时会通过绩查查查验游戏 ID，随后在本群发布绑定后结束的公开海斗战报。"
)
ERRORS = {
    "unconfigured": "海斗数据源还未配置，请机器人维护者配置绩查查 API Token。",
    "auth": "战绩接口拒绝了授权，请维护者核对 API Token 和接口权限。",
    "private": "该账号的生涯未公开，无法绑定。",
    "not_found": "这个大区没查到该英雄联盟 ID，请核对昵称、数字 ID 和大区。",
    "rate_limit": "战绩接口已限流，请稍后再试。",
    "connection": "暂时连不上战绩接口，请稍后再试。",
    "schema": "战绩接口返回了无法识别的数据，请维护者核对接口版本。",
    "upstream": "战绩接口暂时未能完成查询，请稍后再试。",
}


def _group_key(event):
    platform = str(event.get_platform_id() or "")
    bot = str(event.get_self_id() or "")
    group = str(event.get_group_id() or "")
    if not (platform and bot and group and event.unified_msg_origin):
        return None
    return hashlib.sha256(json.dumps([platform, bot, group], ensure_ascii=False).encode()).hexdigest()


@register(PLUGIN_NAME, "awesomehy", "监测国服海克斯大乱斗并推送群聊点评", "1.1.0")
class AramMayhemPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.engine = None
        self.task = None
        self.sync_task = None
        self.aramhex = None
        self.assets = None
        self.assets_retry_at = 0.0

    async def initialize(self):
        if self.engine is not None:
            return
        token = os.environ.get("CHACHACHA_API_TOKEN") or self.config.get("api_token", "")
        token = str(token or "").strip().removeprefix("Bearer ").strip()
        interval = max(120, min(3600, number(self.config.get("poll_interval_seconds")) or 600))
        sync_hours = max(1, min(168, number(self.config.get("aramhex_sync_interval_hours")) or 24))
        raw_queues = self.config.get("mayhem_queue_ids", [str(DEFAULT_QUEUE)])
        queues = {queue for item in raw_queues if (queue := number(item))} if isinstance(raw_queues, list) else set()
        directory = StarTools.get_data_dir(PLUGIN_NAME)
        self.aramhex = AramHex(directory / "aramhex", sync_hours * 3600)
        store = Store(directory / "state.sqlite3")
        provider = Chachacha(token)
        self.engine = Engine(store, provider, self._send, logger, interval, queues or {DEFAULT_QUEUE}, review=self._model_review)
        self.sync_task = asyncio.create_task(self._sync_aramhex(sync_hours * 3600), name=f"{PLUGIN_NAME}:aramhex")
        if provider.configured:
            self.task = asyncio.create_task(self.engine.run(), name=f"{PLUGIN_NAME}:watch")

    async def terminate(self):
        tasks = [task for task in (self.task, self.sync_task) if task is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        self.task = self.sync_task = None
        if self.engine is not None:
            self.engine.store.close()
            self.engine = None

    async def _sync_aramhex(self, interval):
        while True:
            try:
                await self.aramhex.refresh_if_due()
                if self.aramhex.last_error:
                    logger.warning("AramHex 数据同步未完成，继续使用可用的本地快照")
            except Exception:
                logger.warning("AramHex 数据同步遇到本地错误")
            await asyncio.sleep(interval)

    async def _model_review(self, match, team_id, umo):
        preferred = str(self.config.get("review_provider_id") or "").strip()
        provider_id = preferred or await self.context.get_current_chat_provider_id(umo=umo)
        patch = _patch(match.game_version)
        if (
            self.assets is None
            or self.assets.patch != patch
            or (self.assets.warnings and time.monotonic() >= self.assets_retry_at)
        ):
            self.assets = await asyncio.to_thread(GameAssets.load, match.game_version)
            self.assets_retry_at = time.monotonic() + 1800
        snapshot = self.aramhex.snapshot(match.game_version)
        payload = build_match_payload(match, team_id, self.assets, snapshot)
        template = str(self.config.get("review_prompt") or "").strip() or DEFAULT_PROMPT
        prompt = render_prompt(template, payload)
        try:
            return await self._generate_review(provider_id, prompt)
        except Exception:
            if not preferred:
                raise
            fallback = await self.context.get_current_chat_provider_id(umo=umo)
            if fallback == preferred:
                raise
            logger.warning("海斗指定模型不可用，改用群会话的聊天模型")
            return await self._generate_review(fallback, prompt)

    async def _generate_review(self, provider_id, prompt):
        response = await asyncio.wait_for(
            self.context.llm_generate(chat_provider_id=provider_id, prompt=prompt),
            timeout=60,
        )
        result = response.completion_text
        if not isinstance(result, str) or not 0 < len(result.strip()) <= 2000:
            raise ValueError("海斗模型点评为空或过长")
        return result.strip()

    async def _send(self, umo, text):
        return await self.context.send_message(umo, MessageChain().message(text))

    @filter.command("海斗", alias={"aram"})
    async def aram(self, event: AstrMessageEvent, arguments: GreedyStr = ""):
        """在本群绑定或解绑自己的英雄联盟账号，查看绑定状态。"""
        event.should_call_llm(False)
        event.stop_event()
        try:
            text = await self._command(event, arguments.strip())
        except ProviderError as error:
            text = ERRORS.get(error.code, ERRORS["upstream"])
        except Exception:
            logger.warning("海斗指令遇到本地错误")
            text = "海斗插件暂时不可用，请维护者检查。"
        yield event.plain_result(text).stop_event()

    async def _command(self, event, arguments):
        sender = str(event.get_sender_id() or "")
        chat = _group_key(event) if not event.is_private_chat() else None
        if not chat or not sender:
            return "请在要接收战报的群里使用海斗指令。"
        engine = self.engine
        if engine is None:
            return "海斗插件正在加载，请稍后再试。"
        if arguments == "状态":
            binding = engine.store.get(chat, sender)
            if binding is None:
                return "你在本群还没有绑定账号。\n" + USAGE
            status = f"本群已绑定 {binding.riot_id}（{binding.account.area}）。"
            if not engine.provider.configured:
                return status + "\n" + ERRORS["unconfigured"]
            if engine.last_error:
                return status + "\n" + ERRORS.get(engine.last_error, ERRORS["upstream"])
            return status + f" 轮询间隔 {engine.interval} 秒。"
        if arguments == "解绑":
            removed = await engine.unbind(chat, sender)
            return "已解绑你在本群的账号。" if removed else "你在本群还没有绑定账号。"
        if not arguments.startswith("绑定 "):
            return USAGE
        try:
            riot_id, area = parse_binding(arguments.removeprefix("绑定 "))
        except ValueError:
            return "请输入完整的昵称和数字 ID，例如 /海斗 绑定 星星汽水#12345 艾欧尼亚。"
        if not engine.provider.configured:
            raise ProviderError("unconfigured")
        area = area or str(self.config.get("default_area", "") or "").strip()
        if not re.fullmatch(r"[^\s#＃]{1,24}", area):
            return "请在数字 ID 后加上游戏大区，例如 /海斗 绑定 星星汽水#12345 艾欧尼亚。"
        area, existing = await engine.bind(chat, sender, str(event.unified_msg_origin), riot_id, area)
        if existing:
            return f"{riot_id}（{area}）已在本群监测。"
        return f"已绑定 {riot_id}（{area}）。之后结束的海克斯大乱斗会在本群出战报。"
