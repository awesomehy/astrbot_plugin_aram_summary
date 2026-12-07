"""Match-version reference statistics from the public AramHex data repository."""

import asyncio
import hashlib
import http.client
import json
import os
import re
import time
import zlib
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from .game_assets import _patch


REPO = "czgreat/aramhex-data"
REPO_URL = f"https://github.com/{REPO}"
DATA_FILES = ("heroes.json", "hero_augments.json", "augments.json")
MANIFEST_FILE = "manifest.json"
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_DATA_BYTES = 24 * 1024 * 1024


@dataclass(frozen=True)
class Snapshot:
    heroes: dict
    hero_augments: dict
    augments: dict
    reference: dict


def _checksum(body):
    return hashlib.sha256(body).hexdigest()


def _download(path, ref, limit, digest=None):
    raw = f"https://raw.githubusercontent.com/{REPO}/{ref}/{path}"
    api = f"https://api.github.com/repos/{REPO}/contents/{path}?ref={ref}"
    sources = [(raw, "application/json"), (api, "application/vnd.github.raw+json")]
    if ref != "main":
        sources.insert(1, (f"https://cdn.jsdelivr.net/gh/{REPO}@{ref}/{path}", "application/json"))
    for url, accept in sources:
        request = Request(url, headers={"Accept": accept, "User-Agent": "AstrBot AramMayhem"})
        try:
            with urlopen(request, timeout=8) as response:
                body = response.read(limit + 1)
        except (OSError, http.client.HTTPException):
            continue
        if len(body) > limit:
            continue
        if digest is None and body.lstrip().startswith(b"{"):
            return body
        if digest is not None and _checksum(body) == digest:
            return body
    raise ValueError("AramHex 数据源不可用或校验失败")


def _manifest_valid(manifest):
    if not isinstance(manifest, dict):
        return False
    patch = manifest.get("patch")
    files = manifest.get("files")
    seq = manifest.get("seq")
    return (
        isinstance(patch, str)
        and _patch(patch) == patch
        and manifest.get("path") == f"patches/{patch}/normal"
        and manifest.get("mode") == "normal"
        and isinstance(seq, int)
        and not isinstance(seq, bool)
        and seq > 0
        and isinstance(manifest.get("snapshot_at"), str)
        and isinstance(files, dict)
        and all(
            isinstance(files.get(name), dict)
            and re.fullmatch(r"[0-9a-f]{64}", str(files[name].get("sha256", "")))
            for name in DATA_FILES
        )
    )


def _parse_snapshot(manifest, bodies):
    if not _manifest_valid(manifest):
        raise ValueError("AramHex 清单格式无效")
    stats = []
    for name in DATA_FILES:
        body = bodies[name]
        if _checksum(body) != manifest["files"][name]["sha256"]:
            raise ValueError("AramHex 数据校验失败")
        data = json.loads(body)
        if not isinstance(data, dict) or not data:
            raise ValueError("AramHex 数据格式无效")
        stats.append(data)
    return Snapshot(
        *stats,
        reference={
            "source": f"{REPO_URL}/tree/data-v{manifest['seq']}/{manifest['path']}",
            "patch": manifest["patch"],
            "mode": "normal",
            "snapshot_at": manifest["snapshot_at"],
            "license": "CC BY-NC 4.0",
        },
    )


def _read_limited(archive, name, limit):
    with archive.open(name) as stream:
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise ValueError("AramHex 缓存过大")
    return body


def _read_cache(path, patch):
    try:
        with ZipFile(path) as archive:
            manifest = json.loads(_read_limited(archive, MANIFEST_FILE, MAX_MANIFEST_BYTES))
            if not _manifest_valid(manifest) or manifest["patch"] != patch:
                return None
            bodies = {name: _read_limited(archive, name, MAX_DATA_BYTES) for name in DATA_FILES}
        return manifest, _parse_snapshot(manifest, bodies)
    except (OSError, ValueError, KeyError, BadZipFile, RecursionError, zlib.error):
        return None


def _prepare_cache(manifest, bodies):
    snapshot = _parse_snapshot(manifest, bodies)
    with BytesIO() as buffer:
        with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST_FILE, json.dumps(manifest, ensure_ascii=False))
            for name, body in bodies.items():
                archive.writestr(name, body)
        return snapshot, buffer.getvalue()


def _write_cache(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix="aramhex-", suffix=".tmp", delete=False) as file:
        temp = Path(file.name)
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class AramHex:
    def __init__(self, data_dir: Path, interval_seconds: int):
        self.data_dir = Path(data_dir)
        self.interval = max(1, interval_seconds)
        self.last_error = None
        self._next_sync = 0.0
        self._lock = asyncio.Lock()
        self._cache = {}
        self._wanted = set()

    def snapshot(self, game_version):
        """Return the cached normal-rules snapshot for this patch, if one is available."""
        patch = _patch(game_version)
        if not patch:
            return None
        if patch not in self._cache:
            self._cache[patch] = _read_cache(self.data_dir / f"{patch}.zip", patch)
        cached = self._cache[patch]
        if cached is None:
            self._wanted.add(patch)
            return None
        return cached[1]

    async def refresh_if_due(self):
        """Refresh the latest normal snapshot, then fill missing historical snapshots."""
        async with self._lock:
            if time.monotonic() < self._next_sync:
                return self.last_error is None
            try:
                latest = await self._read_remote_manifest("latest.json")
                if not _manifest_valid(latest):
                    raise ValueError("AramHex 清单格式无效")
                await self._install(latest)
                if self._wanted:
                    index = await self._read_remote_manifest("index.json")
                    datasets = index.get("datasets") if isinstance(index, dict) else None
                    if not isinstance(datasets, list):
                        raise ValueError("AramHex 索引格式无效")
                    for manifest in sorted(
                        (row for row in datasets if _manifest_valid(row)),
                        key=lambda row: row["seq"],
                        reverse=True,
                    ):
                        if manifest["patch"] in self._wanted:
                            await self._install(manifest)
                self.last_error = None
            except (OSError, ValueError, RecursionError):
                self.last_error = "AramHex 数据暂未更新，保留已校验的快照"
            finally:
                self._next_sync = time.monotonic() + self.interval
            return self.last_error is None

    @staticmethod
    async def _read_remote_manifest(name):
        body = await asyncio.to_thread(_download, name, "main", MAX_MANIFEST_BYTES)
        return json.loads(body)

    async def _install(self, manifest):
        patch = manifest["patch"]
        path = self.data_dir / f"{patch}.zip"
        if patch not in self._cache:
            self._cache[patch] = await asyncio.to_thread(_read_cache, path, patch)
        current = self._cache[patch]
        if current and current[0]["seq"] >= manifest["seq"]:
            self._wanted.discard(patch)
            return
        files = await asyncio.gather(
            *(
                asyncio.to_thread(
                    _download,
                    f"{manifest['path']}/{name}",
                    f"data-v{manifest['seq']}",
                    MAX_DATA_BYTES,
                    manifest["files"][name]["sha256"],
                )
                for name in DATA_FILES
            ),
        )
        bodies = dict(zip(DATA_FILES, files, strict=True))
        snapshot, content = await asyncio.to_thread(_prepare_cache, manifest, bodies)
        _write_cache(path, content)
        self._cache[patch] = manifest, snapshot
        self._wanted.discard(patch)
