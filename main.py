import asyncio
import hashlib
import json
import os
import re
import time
from base64 import b64encode
from contextlib import suppress
from functools import partial

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.star.filter.command import GreedyStr

from .aramhex import AramHex
from .engine import Engine
from .game_assets import GameAssets, _patch
from .matches import DEFAULT_QUEUE, number, parse_binding
from .provider import Chachacha, ProviderError
from .report import (
    DEFAULT_PROMPT, Review, append_settlement_prompt, build_match_payload, read_settlement_review, render_prompt,
)
from .settlement import build_settlement
from .store import Store


PLUGIN_NAME = "astrbot_plugin_aram_summary"
LEGACY_DEFAULT_PROMPT_HASHES = (
    "e79a90dac3bd963205899ed090f276c8660ee9706487c911d2f35a09e27b9d44",
    "074566369405e18766f5a92a47c33ba46fb34c628904a02e22714c565c7a6063",
)
USAGE = (
    "海斗战报\n"
    "/海斗绑定 昵称#数字ID [大区]，在当前会话绑定账号\n"
    "/海斗战绩 [数字]，点评最近第几场，默认最近一场\n"
    "/海斗 状态，查看自己的绑定\n"
    "/海斗 解绑，解除当前会话的绑定\n"
    "群聊和私聊都可用指令查询。开启自动轮询后，群聊还可接收新对局战报。"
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


def _scope_key(event, sender, private):
    platform = str(event.get_platform_id() or "")
    bot = str(event.get_self_id() or "")
    if not (platform and sender and event.unified_msg_origin):
        return None
    if private:
        parts = [platform, bot, "private", sender]
    else:
        group = str(event.get_group_id() or "")
        if not (bot and group):
            return None
        parts = [platform, bot, group]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


@register(PLUGIN_NAME, "awesomehy", "查询国服海克斯大乱斗并生成群聊或私聊点评", "1.3.1")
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
        self.settlement_directory = None

    async def initialize(self):
        if self.engine is not None:
            return
        configured_prompt = str(self.config.get("review_prompt") or "").replace("\r\n", "\n").strip()
        prompt_hash = hashlib.sha256(configured_prompt.encode("utf-8")).hexdigest()
        if not configured_prompt or prompt_hash in LEGACY_DEFAULT_PROMPT_HASHES:
            self.config["review_prompt"] = DEFAULT_PROMPT
            try:
                self.config.save_config()
            except OSError:
                logger.warning("海斗默认提示词已加载，暂未能保存到插件设置")
        token = os.environ.get("CHACHACHA_API_TOKEN") or self.config.get("api_token", "")
        token = str(token or "").strip().removeprefix("Bearer ").strip()
        interval = max(120, min(3600, number(self.config.get("poll_interval_seconds")) or 600))
        sync_hours = max(1, min(168, number(self.config.get("aramhex_sync_interval_hours")) or 24))
        raw_queues = self.config.get("mayhem_queue_ids", [str(DEFAULT_QUEUE)])
        queues = {queue for item in raw_queues if (queue := number(item))} if isinstance(raw_queues, list) else set()
        directory = StarTools.get_data_dir(PLUGIN_NAME)
        self.aramhex = AramHex(directory / "aramhex", sync_hours * 3600)
        self.settlement_directory = directory / "settlement"
        store = Store(directory / "state.sqlite3")
        provider = Chachacha(token)
        self.engine = Engine(
            store, provider, self._send, logger, interval, queues or {DEFAULT_QUEUE},
            review=self._model_review,
            decorate_review=self._attach_settlement_image if self.config.get("generate_settlement_image") is True else None,
        )
        self.sync_task = asyncio.create_task(self._sync_aramhex(sync_hours * 3600), name=f"{PLUGIN_NAME}:aramhex")
        if self.config.get("enable_auto_poll") is True and provider.configured:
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
        with_image = self.config.get("generate_settlement_image") is True
        if with_image:
            settlement = build_settlement(match, team_id, self.assets)
            prompt = append_settlement_prompt(prompt, settlement.prompt_facts())
        try:
            text = await self._generate_review(provider_id, prompt)
        except Exception:
            if not preferred:
                raise
            fallback = await self.context.get_current_chat_provider_id(umo=umo)
            if fallback == preferred:
                raise
            logger.warning("海斗指定模型不可用，改用群会话的聊天模型")
            text = await self._generate_review(fallback, prompt)
        return read_settlement_review(text) if with_image else text

    async def _attach_settlement_image(self, match, team_id, names, review):
        text = review.text if isinstance(review, Review) else review
        reason = review.reason if isinstance(review, Review) else None
        assets = self.assets if self.assets and self.assets.patch == _patch(match.game_version) else None
        try:
            from .settlement_assets import make_settlement_image

            card = build_settlement(match, team_id, assets, names)
            image = await asyncio.to_thread(
                make_settlement_image, card, match, team_id, self.settlement_directory, reason=reason,
            )
        except Exception:
            logger.warning("海斗结算图生成失败，本局仅发送文字点评")
            return text
        return Review(text, image=image)

    async def _generate_review(self, provider_id, prompt):
        response = await asyncio.wait_for(
            self.context.llm_generate(chat_provider_id=provider_id, prompt=prompt),
            timeout=60,
        )
        result = response.completion_text
        if not isinstance(result, str) or not 0 < len(result.strip()) <= 2000:
            raise ValueError("海斗模型点评为空或过长")
        return result.strip()

    @staticmethod
    async def _send_review(send, review):
        text = review.text if isinstance(review, Review) else review
        sent = await send(MessageChain().message(text))
        if sent is not False and isinstance(review, Review) and review.image:
            try:
                image = MessageChain().base64_image(b64encode(review.image).decode("ascii"))
                image_sent = await send(image)
            except Exception:
                image_sent = False
            if image_sent is False:
                logger.warning("海斗结算图发送失败，文字点评已发送")
        return sent

    async def _send(self, umo, review):
        return await self._send_review(partial(self.context.send_message, umo), review)

    @filter.command("海斗", alias={"aram"})
    async def aram(self, event: AstrMessageEvent, arguments: GreedyStr):
        """查看海斗命令或管理当前会话中的账号绑定。"""
        yield await self._reply(event, arguments.strip())

    @filter.command("海斗绑定")
    async def aram_bind(self, event: AstrMessageEvent, arguments: GreedyStr):
        """绑定英雄联盟账号。用法：海斗绑定 昵称#数字ID 大区。"""
        yield await self._reply(event, f"绑定 {arguments}".strip())

    @filter.command("海斗战绩")
    async def aram_history(self, event: AstrMessageEvent, arguments: GreedyStr):
        """生成已绑定账号的最近第几场海斗点评，默认最近一场。"""
        yield await self._reply(event, f"战绩 {arguments}".strip())

    async def _reply(self, event, arguments):
        event.should_call_llm(False)
        event.stop_event()
        try:
            text = await self._command(event, arguments.strip())
        except ProviderError as error:
            text = ERRORS.get(error.code, ERRORS["upstream"])
        except Exception:
            logger.warning("海斗指令遇到本地错误")
            text = "海斗插件暂时不可用，请维护者检查。"
        if isinstance(text, Review):
            if text.image:
                await self._send_review(event.send, text)
                return event.make_result().stop_event()
            text = text.text
        return event.plain_result(text).stop_event()

    async def _command(self, event, arguments):
        sender = str(event.get_sender_id() or "")
        private = event.is_private_chat()
        chat = _scope_key(event, sender, private)
        if not chat:
            return "无法识别当前会话，请在群聊或私聊中使用海斗指令。"
        engine = self.engine
        if engine is None:
            return "海斗插件正在加载，请稍后再试。"
        parts = arguments.split(maxsplit=1)
        action = parts[0] if parts else ""
        details = parts[1] if len(parts) > 1 else ""
        scope = "当前私聊" if private else "本群"
        if arguments == "状态":
            binding = engine.store.get(chat, sender)
            if binding is None:
                return f"你在{scope}还没有绑定账号。\n" + USAGE
            status = f"{scope}已绑定 {binding.riot_id}（{binding.account.area}）。"
            if not engine.provider.configured:
                return status + "\n" + ERRORS["unconfigured"]
            if private:
                return status + " 使用 /海斗战绩 查询点评。"
            if self.task is None:
                return status + " 自动轮询已关闭，使用 /海斗战绩 查询点评。"
            if engine.last_error:
                return status + "\n" + ERRORS.get(engine.last_error, ERRORS["upstream"])
            return status + f" 轮询间隔 {engine.interval} 秒。"
        if arguments == "解绑":
            removed = await engine.unbind(chat, sender)
            return f"已解除你在{scope}的账号绑定。" if removed else f"你在{scope}还没有绑定账号。"
        if action == "战绩":
            position = number(details) if details else 1
            if not position:
                return "请输入正整数，例如 /海斗战绩 2。留空查最近一场。"
            binding = engine.store.get(chat, sender)
            if binding is None:
                return f"请先在{scope}使用 /海斗绑定 昵称#数字ID 大区。"
            review = await engine.review_recent(binding, position, umo=str(event.unified_msg_origin))
            return review or f"没有查到最近第 {position} 场已结算的海克斯大乱斗。"
        if action != "绑定":
            return USAGE
        try:
            riot_id, area = parse_binding(details)
        except ValueError:
            return "请输入完整的昵称和数字 ID，例如 /海斗绑定 星星汽水#12345 艾欧尼亚。"
        if not engine.provider.configured:
            raise ProviderError("unconfigured")
        area = area or str(self.config.get("default_area", "") or "").strip()
        if not re.fullmatch(r"[^\s#＃]{1,24}", area):
            return "请在数字 ID 后加上游戏大区，例如 /海斗绑定 星星汽水#12345 艾欧尼亚。"
        area, existing = await engine.bind(chat, sender, str(event.unified_msg_origin), riot_id, area, auto_watch=not private)
        if private:
            return f"当前私聊已绑定 {riot_id}（{area}）。发送 /海斗战绩 查询最近一场。"
        if self.task is None:
            return f"本群已绑定 {riot_id}（{area}）。发送 /海斗战绩 查询最近一场。"
        if existing:
            return f"{riot_id}（{area}）已在本群监测。"
        return f"已绑定 {riot_id}（{area}）。之后结束的海克斯大乱斗会在本群出战报。"
