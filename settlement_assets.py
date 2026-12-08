"""Cache public champion portraits and a CJK font for on-demand settlement cards."""

import hashlib
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

from .game_assets import TENCENT
from .settlement_image import _font_paths, render_settlement_image


IMAGE_HEADERS = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")
PORTRAIT_LIMIT = 512 * 1024
FONT_LIMIT = 22 * 1024 * 1024
# Noto Sans SC Regular from Google Fonts, distributed under the SIL OFL.
FONT_URL = "https://fonts.gstatic.com/s/notosanssc/v41/k3kCo84MPvpLmixcA63oeAL7Iqp5IZJF9bmaG9_FnYw.ttf"
FONT_SHA256 = "450625c8d46ab3df97b7904ded955ec2746d17ec76740cb1e91d1ba63a0f89af"


def _download(url, limit, *, timeout):
    request = Request(url, headers={"User-Agent": "AstrBot ARAM Settlement"})
    with urlopen(request, timeout=timeout) as response:
        content = response.read(limit + 1)
    if not content or len(content) > limit:
        raise ValueError("public image asset exceeds size limit")
    return content


def _save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as output:
        temporary = Path(output.name)
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _portrait(champion, directory):
    alias = champion.champion
    if champion.champion_id is None or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,39}", alias):
        return champion.champion_id, None
    path = directory / "portraits" / f"{champion.champion_id}-{alias}.img"
    try:
        with path.open("rb") as cached:
            data = cached.read(PORTRAIT_LIMIT + 1)
        if data.startswith(IMAGE_HEADERS) and len(data) <= PORTRAIT_LIMIT:
            return champion.champion_id, data
    except OSError:
        pass
    try:
        data = _download(f"{TENCENT}champion/{alias}.png", PORTRAIT_LIMIT, timeout=5)
        if not data.startswith(IMAGE_HEADERS):
            return champion.champion_id, None
    except (OSError, ValueError):
        return champion.champion_id, None
    try:
        _save(path, data)
    except OSError:
        pass
    return champion.champion_id, data


def load_portraits(match, team_id, directory):
    players = {player.champion_id: player for player in match.players if player.team == team_id}
    with ThreadPoolExecutor(max_workers=5) as pool:
        downloaded = pool.map(lambda player: _portrait(player, directory), players.values())
        return {champion: image for champion, image in downloaded if image is not None}


def _font_override(directory):
    try:
        _font_paths(None)
    except RuntimeError:
        path = directory / f"NotoSansSC-{FONT_SHA256[:12]}.ttf"
        if not path.is_file():
            content = _download(FONT_URL, FONT_LIMIT, timeout=15)
            if hashlib.sha256(content).hexdigest() != FONT_SHA256:
                raise ValueError("public font checksum mismatch")
            _save(path, content)
        return path
    return None


def make_settlement_image(card, match, team_id, directory, *, reason=None):
    font = _font_override(directory)
    portraits = load_portraits(match, team_id, directory)
    return render_settlement_image(card, portraits, reason=reason, font_path=font)
