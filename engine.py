import asyncio
import time
from collections import defaultdict

from .matches import render_review
from .provider import ProviderError
from .store import Binding


HOUR = 3600_000
LOOKBACK = 36 * HOUR
OVERLAP = HOUR // 2
GLOBAL_ERRORS = {"auth", "rate_limit", "connection", "unconfigured"}
REMAKE_REPLY = "本局是重开对局。"


class Engine:
    def __init__(self, store, provider, send, logger, interval, queues, *, review=None, decorate_review=None):
        self.store = store
        self.provider = provider
        self.send = send
        self.logger = logger
        self.interval = interval
        self.queues = queues
        self.review = review
        self.decorate_review = decorate_review
        self.binding_lock = asyncio.Lock()
        self.last_error = None

    async def bind(self, chat, sender, umo, riot_id, area, *, auto_watch=True):
        async with self.binding_lock:
            account = await self.provider.resolve(riot_id, area)
            previous = self.store.get(chat, sender)
            bound_at = time.time_ns() // 1_000_000
            self.store.put(Binding(chat, sender, umo, account, str(riot_id), bound_at, auto_watch))
            return account.area, previous is not None and previous.account == account

    async def unbind(self, chat, sender):
        async with self.binding_lock:
            return self.store.unbind(chat, sender)

    async def review_recent(self, binding, position, *, umo):
        match = await self.provider.nth_recent(binding.account, self.queues, position)
        if match is None:
            return None
        if match.is_remake:
            return REMAKE_REPLY
        match = await self._load_detail(binding.account, match)
        if match.queue not in self.queues:
            raise ProviderError("schema")
        if match.is_remake:
            return REMAKE_REPLY
        if (
            not match.complete
            or not any(player.puuid == binding.account.puuid for player in match.players)
        ):
            raise ProviderError("schema")
        return await self._review(match, [binding], umo=umo)

    async def _load_detail(self, account, match):
        if match.duration is not None and match.complete and (self.review is None or match.has_review_stats):
            return match
        try:
            detail = await self.provider.detail(account, match.game_id)
        except ProviderError as error:
            self.last_error = error.code
            if match.duration is None or not match.complete:
                raise
            return match
        if detail.is_remake:
            return detail
        if detail.duration is None:
            if match.duration is None:
                raise ProviderError("schema")
            return match
        return detail if detail.complete or not match.complete or match.duration is None else match

    def _groups(self, match, chat=None):
        participants = {p.puuid for p in match.players}
        groups = defaultdict(list)
        for binding in self.store.bindings(chat, watching=True):
            if binding.account.puuid in participants and match.ended_at > binding.bound_at:
                groups[binding.chat].append(binding)
        return groups

    async def _review(self, match, bindings, *, umo=None):
        names = {binding.account.puuid: binding.riot_id for binding in reversed(bindings)}
        if self.review is None and self.decorate_review is None:
            return render_review(match, names)
        primary = bindings[0]
        team_id = next(p.team for p in match.players if p.puuid == primary.account.puuid)
        result = None
        if self.review is not None:
            try:
                result = await self.review(match, team_id, umo or primary.umo)
            except Exception:
                self.logger.warning("海斗模型点评不可用，本局改发简报")
        result = result or render_review(match, names, team_id=team_id)
        if self.decorate_review is not None:
            return await self.decorate_review(match, team_id, names, result)
        return result

    async def _publish(self, match):
        needs_retry = False
        for chat in self._groups(match):
            # An earlier group's send can yield long enough for this group's bindings to change.
            bindings = self._groups(match, chat).get(chat)
            if not bindings:
                continue
            if chat in self.store.sent_to(match.game_id):
                continue
            text = await self._review(match, bindings)
            current = self._groups(match, chat).get(chat)
            if not current or current[0] != bindings[0]:
                needs_retry |= bool(current)
                continue
            if not self.store.reserve(chat, match.game_id):
                continue
            try:
                found_platform = await self.send(current[0].umo, text)
            except asyncio.CancelledError:
                self.store.finish(chat, match.game_id, "uncertain")
                raise
            except Exception:
                self.store.finish(chat, match.game_id, "uncertain")
                self.logger.warning("海斗战报发送结果不确定，已保留去重记录")
            else:
                if found_platform is False:
                    self.store.release(chat, match.game_id)
                    needs_retry = True
                else:
                    self.store.finish(chat, match.game_id, "sent")
        return needs_retry

    async def poll(self, now=None):
        if not self.provider.configured:
            return
        now = time.time_ns() // 1_000_000 if now is None else now
        self.last_error = None
        accounts = defaultdict(list)
        for binding in self.store.bindings(watching=True):
            accounts[binding.account].append(binding)

        # Prefer overdue accounts after an interrupted or rate-limited round.
        checks = {account: self.store.last_checked(account) for account in accounts}
        candidates = defaultdict(dict)
        checked = set()
        deferred = set()
        for account in sorted(accounts, key=checks.get):
            bindings = accounts[account]
            since = max(min(b.bound_at for b in bindings), now - LOOKBACK, checks[account] - OVERLAP)
            try:
                matches = await self.provider.recent(account, since)
            except ProviderError as error:
                self.last_error = error.code
                if error.code in GLOBAL_ERRORS:
                    break
                continue
            checked.add(account)
            for match in matches:
                if not match.is_remake and match.queue in self.queues and since <= match.ended_at <= now:
                    candidates[match.game_id][account] = match

        ordered = sorted(candidates.values(), key=lambda by_account: next(iter(by_account.values())).ended_at)
        for by_account in ordered:
            match = max(by_account.values(), key=lambda item: (item.complete, item.has_review_stats, len(item.players)))
            sent = self.store.sent_to(match.game_id)
            pending_chats = {
                binding.chat for account in by_account for binding in accounts[account]
                if match.ended_at > binding.bound_at
            } | self._groups(match).keys()
            if not pending_chats - sent:
                continue
            try:
                match = await self._load_detail(next(iter(by_account)), match)
            except ProviderError:
                deferred.update(by_account)
                continue
            if match.is_remake:
                continue
            if match.queue not in self.queues or not match.complete or not now - LOOKBACK <= match.ended_at <= now:
                deferred.update(by_account)
                continue
            if not {p.puuid for p in match.players}.intersection(account.puuid for account in by_account):
                self.last_error = "schema"
                deferred.update(by_account)
                continue
            if await self._publish(match):
                deferred.update(by_account)

        for account in checked - deferred:
            self.store.checked(account, now)

    async def run(self):
        while True:
            try:
                await self.poll()
                if self.last_error:
                    self.logger.warning("海斗战绩轮询未全部完成：%s", self.last_error)
            except Exception:
                self.logger.warning("海斗战绩轮询遇到本地错误")
            await asyncio.sleep(self.interval)
