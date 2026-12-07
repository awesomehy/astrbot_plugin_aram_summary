import asyncio
import json
import time
from email.utils import parsedate_to_datetime
from itertools import count
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .matches import Account, Match, number


API_URL = "https://cha.888mb.cn/api/league/"
PAGE_SIZE = 15
MAX_RESPONSE_BYTES = 3 * 1024 * 1024


class ProviderError(Exception):
    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _retry_after(value):
    if not value:
        return 60
    try:
        seconds = int(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp() - time.time()
        return max(30, min(seconds, 86400))
    except (OverflowError, TypeError, ValueError):
        return 60


class Chachacha:
    def __init__(self, token):
        self.token = token.strip()
        self.lock = asyncio.Lock()
        self.retry_until = 0.0
        self.opener = build_opener(NoRedirect())

    @property
    def configured(self):
        return bool(self.token)

    def _request_bytes(self, endpoint, params):
        request = Request(
            API_URL + endpoint + "?" + urlencode(params),
            data=b"",
            headers={"Authorization": "Bearer " + self.token, "Accept": "application/json"},
            method="POST",
        )
        try:
            with self.opener.open(request, timeout=12) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            with error:
                raise self._status_error(error.code, error.headers.get("Retry-After")) from None
        except (OSError, URLError, ValueError):
            raise ProviderError("connection") from None
        if len(body) > MAX_RESPONSE_BYTES:
            raise ProviderError("schema")
        return body

    def _request(self, endpoint, params):
        body = self._request_bytes(endpoint, params)
        try:
            envelope = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            raise ProviderError("schema") from None
        if not isinstance(envelope, dict):
            raise ProviderError("schema")
        code = number(envelope.get("code", envelope.get("status")))
        if code != 200:
            raise self._status_error(code)
        if "data" not in envelope:
            raise ProviderError("schema")
        return envelope["data"]

    @staticmethod
    def _status_error(code, retry_after=None):
        if code in (401, 403):
            return ProviderError("auth")
        if code == 404:
            return ProviderError("not_found")
        if code == 429:
            return ProviderError("rate_limit", _retry_after(retry_after))
        return ProviderError("upstream")

    async def _call(self, endpoint, **params):
        if not self.configured:
            raise ProviderError("unconfigured")
        async with self.lock:
            if time.monotonic() < self.retry_until:
                raise ProviderError("rate_limit")
            try:
                return await asyncio.to_thread(self._request, endpoint, params)
            except ProviderError as error:
                if error.retry_after is not None:
                    self.retry_until = time.monotonic() + error.retry_after
                raise

    async def resolve(self, riot_id, area):
        data = await self._call("getUserInfo", gameName=riot_id.name, tagLine=riot_id.tag, area=area)
        if not isinstance(data, dict):
            raise ProviderError("schema")
        if "privacy" not in data:
            raise ProviderError("schema")
        if data["privacy"] != "PUBLIC":
            raise ProviderError("private")
        puuid = data.get("puuid")
        canonical_area = data.get("area", area)
        if not isinstance(puuid, str) or not 0 < len(puuid) <= 128:
            raise ProviderError("schema")
        if not isinstance(canonical_area, str) or not 0 < len(canonical_area) <= 24:
            raise ProviderError("schema")
        return Account(puuid, canonical_area)

    async def _record_page(self, account, page):
        # The documented queue=0 returns all modes. Callers filter the actual queue ID.
        rows = await self._call(
            "getRecordPage",
            id=account.puuid,
            area=account.area,
            pageNumber=page,
            pageSize=PAGE_SIZE,
            queue=0,
        )
        if not isinstance(rows, list):
            raise ProviderError("schema")
        try:
            parsed = [match for row in rows if (match := Match.parse(row)) is not None]
        except ValueError:
            raise ProviderError("schema") from None
        return rows, parsed

    async def recent(self, account, since, *, max_pages=4):
        matches = {}
        for page in range(1, max_pages + 1):
            rows, parsed = await self._record_page(account, page)
            matches.update((m.game_id, m) for m in parsed if m.ended_at >= since)
            if len(rows) < PAGE_SIZE or any(m.ended_at < since for m in parsed):
                break
        return matches.values()

    async def nth_recent(self, account, queues, position):
        """Return the one-based match in the newest-first history for those queues."""
        if type(position) is not int or position < 1:
            raise ValueError("position")
        seen_games = set()
        seen_pages = set()
        for page in count(1):
            rows, parsed = await self._record_page(account, page)
            # Include remakes in the signature so different pages without eligible games can advance.
            signature = frozenset(
                number(row.get("info", row.get("json", row))["gameId"]) for row in rows
            )
            if signature in seen_pages:
                break
            seen_pages.add(signature)
            for match in sorted(parsed, key=lambda m: (m.ended_at, int(m.game_id)), reverse=True):
                if match.queue not in queues or match.game_id in seen_games:
                    continue
                seen_games.add(match.game_id)
                position -= 1
                if position == 0:
                    return match
            if len(rows) < PAGE_SIZE:
                break
        return None

    async def detail(self, account, game_id):
        data = await self._call("getGameDetail", matchId=game_id, area=account.area)
        try:
            match = Match.parse(data)
        except ValueError:
            raise ProviderError("schema") from None
        if match is None or match.game_id != game_id:
            raise ProviderError("schema")
        return match
