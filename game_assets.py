"""Chinese game assets from public CDN files. No match-service credentials are used."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.request import Request, urlopen


TENCENT = "https://game.gtimg.cn/images/lol/act/img/"
COMMUNITY = "https://raw.communitydragon.org/{patch}/plugins/rcp-be-lol-game-data/global/zh_cn/v1/"
ARAMGG = "https://aramgg.com/data/aram-mayhem-augments.zh_cn.json"
MAX_BYTES = 4 * 1024 * 1024
RARITIES = {
    "kSilver": "白银", "kGold": "黄金", "kPrismatic": "棱彩",
    "0": "白银", "1": "黄金", "2": "棱彩",
}
SLOTS = ("passive", "q", "w", "e", "r")
TEMPLATE = re.compile(r"@[^@]+@|\{\{[^}]+\}\}|[?]\s*(?:%|秒|层|点)")


def _id(value):
    value = str(value)
    return int(value) if re.fullmatch(r"[0-9]{1,12}", value) else None


def _patch(version):
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.\d+)*", str(version or "").strip())
    if not match:
        return None
    major, minor = map(int, match.groups())
    major = {25: 15, 26: 16}.get(major, major)
    return f"{major}.{minor}"


def _plain(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"<\s*(?:br\b[^>]*|/li|/p)>", "\n", value, flags=re.I)
    value = unescape(re.sub(r"</?[A-Za-z][\w-]*(?:\s+[^<>]*)?/?>", "", value))
    return "\n".join(line.strip() for line in value.splitlines() if line.strip()) or None


def _augment_name(value):
    name = _plain(value)
    return name if name and re.search(r"[\u3400-\u9fff]", name) else None


def _effect(value):
    effect = _plain(value)
    return effect if effect and not TEMPLATE.search(effect) else None


def _named(id_value, name, effect, url, version, **extra):
    return {
        "id": id_value,
        "name": name,
        "effect": effect,
        "name_source": url if name else None,
        "effect_source": url if effect else None,
        "name_version": version if name else None,
        "effect_version": version if effect else None,
        **extra,
    }


def _download(url):
    request = Request(url, headers={"Accept": "application/json, */*", "User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=7) as response:
        content = response.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("asset file too large")
    return json.loads(content.decode("utf-8-sig"))


def _fetch(url):
    try:
        return url, _download(url)
    except (OSError, ValueError, RecursionError):
        return url, None


def _rows(value):
    return (row for row in value if isinstance(row, dict)) if isinstance(value, list) else ()


def _dict(value):
    return value if isinstance(value, dict) else {}


class GameAssets:
    """Version-aware name and effect lookups for one game. No files are written."""

    def __init__(self, game_version):
        self.patch = _patch(game_version)
        self.warnings = []
        self._entries = {kind: {} for kind in ("champion", "spell", "item", "augment")}
        self._skills = {}

    @classmethod
    def load(cls, game_version=None):
        self = cls(game_version)
        urls = {
            "heroes": TENCENT + "js/heroList/hero_list.js",
            "spells": TENCENT + "js/summonerskillList/summonerskill_list.js",
            "items": TENCENT + "js/items/items.js",
            "jade_items": TENCENT + "jade/js/items.js",
            "augments": TENCENT + "js/kiwi/kiwi_augments.json",
            "aramgg": ARAMGG,
        }
        if self.patch:
            pinned = COMMUNITY.format(patch=self.patch)
            urls.update(cd_heroes=pinned + "champion-summary.json",
                        cd_spells=pinned + "summoner-spells.json",
                        cd_items=pinned + "items.json",
                        cd_augments=pinned + "cherry-augments.json")
        with ThreadPoolExecutor(max_workers=6) as pool:
            payloads = dict(pool.map(_fetch, urls.values()))
        self.warnings.extend(f"静态资料不可用 {url}" for url, data in payloads.items() if data is None)
        if self.patch:
            self._load_community(pinned, payloads)
        self._load_tencent(urls, payloads)
        self._load_augments(urls, payloads)
        return self

    def _store(self, kind, entry):
        item_id = entry["id"]
        if item_id is None or not entry["name"]:
            return
        previous = self._entries[kind].get(item_id)
        if previous and previous["name_version"] == self.patch and entry["name_version"] != self.patch:
            return
        self._entries[kind][item_id] = entry

    def _load_community(self, base, payloads):
        for kind, filename in {
            "champion": "champion-summary.json",
            "spell": "summoner-spells.json",
            "item": "items.json",
            "augment": "cherry-augments.json",
        }.items():
            url = base + filename
            for row in _rows(payloads[url]):
                item_id = _id(row.get("id"))
                name = _plain(row.get("name"))
                effect = _plain(row.get("description"))
                extra = {}
                if kind == "champion":
                    name, effect = effect or name, None
                    extra["title"] = _plain(row.get("name"))
                if kind == "augment":
                    name = _augment_name(row.get("nameTRA"))
                    effect = _effect(row.get("summaryDescription"))
                    extra["rarity"] = RARITIES.get(str(row.get("rarity")))
                self._store(kind, _named(item_id, name, effect, url, self.patch, **extra))

    def _load_tencent(self, urls, payloads):
        url = urls["heroes"]
        data = _dict(payloads[url])
        for row in _rows(data.get("hero")):
            title = _plain(row.get("name"))
            self._store("champion", _named(
                _id(row.get("heroId")), _plain(row.get("title")) or title,
                None, url, _patch(data.get("version")), title=title,
            ))
        url = urls["spells"]
        data = _dict(payloads[url])
        for key, row in _dict(data.get("summonerskill")).items():
            row = _dict(row)
            self._store("spell", _named(
                _id(key), _plain(row.get("name")), _plain(row.get("description")),
                url, _patch(data.get("version")),
            ))
        for source in ("items", "jade_items"):
            url = urls[source]
            data = _dict(payloads[url])
            version = _patch(data.get("version") or _dict(data.get("meta")).get("version"))
            for row in _rows(data.get("items")):
                effect = _plain(row.get("brawl_mode_desc") or row.get("item_desc") or row.get("description"))
                self._store("item", _named(_id(row.get("itemId")), _plain(row.get("name")), effect, url, version))

    def _load_augments(self, urls, payloads):
        tencent_url = urls["augments"]
        fallback_url = urls["aramgg"]
        fallback = _dict(payloads[fallback_url])
        known = set()
        for row in _rows(payloads[tencent_url]):
            item_id = _id(row.get("augmentID"))
            name = _augment_name(row.get("name_cn"))
            if item_id is None or not name:
                continue
            known.add(item_id)
            previous = self._entries["augment"].get(item_id)
            rarity = RARITIES.get(str(row.get("level"))) or (previous or {}).get("rarity")
            name_entry = _named(item_id, name, None, tencent_url, None, rarity=rarity)
            if previous and previous["name"] == name:
                name_entry["name_verified_version"] = previous["name_version"]
                name_entry["name_verified_source"] = previous["name_source"]
            effect = _effect(row.get("desc"))
            effect_url = tencent_url
            if not effect:
                alternate = _dict(fallback.get(str(item_id)))
                resolved = _effect(alternate.get("tooltip")) or _effect(alternate.get("description"))
                if resolved and name == _augment_name(alternate.get("displayName")):
                    effect = resolved
                    effect_url = fallback_url
                else:
                    effect = _effect(row.get("tooltip"))
            self._entries["augment"][item_id] = {
                **name_entry, "effect": effect, "effect_source": effect_url if effect else None,
            }
        for key, row in fallback.items():
            item_id = _id(key)
            row = _dict(row)
            name = _augment_name(row.get("displayName"))
            if item_id is None or item_id in known or not name:
                continue
            effect = _effect(row.get("tooltip")) or _effect(row.get("description"))
            previous = self._entries["augment"].get(item_id)
            if previous and previous["name"] != name:
                continue
            entry = previous or _named(item_id, name, None, fallback_url, None,
                                       rarity=RARITIES.get(str(row.get("rarity"))))
            if effect and not entry["effect"]:
                entry.update(effect=effect, effect_source=fallback_url, effect_version=None)
            self._entries["augment"][item_id] = entry

    def lookup(self, kind, item_id):
        """Return a JSON-ready mapping. Unknown IDs are represented with null metadata."""
        if kind == "summoner_spell":
            kind = "spell"
        item_id = _id(item_id)
        entry = self._entries[kind].get(item_id)
        result = dict(entry) if entry else _named(item_id, None, None, None, None)
        effect = result["effect"]
        if kind == "item" and item_id == 123430 and effect and "0护盾值" in effect:
            # The Mayhem static tooltip does not substitute this dynamic shield value.
            result["source_effect"] = effect
            if self.patch == "16.23" and result["effect_version"] == self.patch:
                result["effect"] = effect.replace(
                    "0护盾值", "护盾，护盾值为 70–210（随英雄等级成长）+ 15% 法术强度 + 25% 额外攻击力",
                )
                result["effect_value_source"] = "https://raw.communitydragon.org/16.23/game/items.cdtb.bin.json"
            else:
                result["effect"] = effect.replace("0护盾值", "护盾")
                result["effect_note"] = "此版本的静态资料未解析护盾数值。"
        return result

    def champion_skills(self, champion_id):
        """Fetch Chinese passive and Q/W/E/R text on first use of this champion."""
        champion_id = _id(champion_id)
        if not champion_id:
            return []
        if champion_id not in self._skills:
            self._skills[champion_id] = self._champion_skills(champion_id)
        return self._skills[champion_id]

    def _champion_skills(self, champion_id):
        url = TENCENT + f"js/hero/{champion_id}.js"
        _, data = _fetch(url)
        data = _dict(data)
        version = _patch(data.get("version"))
        rows = [row for row in _rows(data.get("spells"))]
        if self.patch and (not rows or version != self.patch):
            alternate_url = COMMUNITY.format(patch=self.patch) + f"champions/{champion_id}.json"
            _, alternate = _fetch(alternate_url)
            alternate = _dict(alternate)
            if alternate:
                passive = {"spellKey": "passive", **_dict(alternate.get("passive"))}
                rows = [passive, *_rows(alternate.get("spells"))]
                url, version = alternate_url, self.patch
        slots = {str(row.get("spellKey")).lower(): row for row in rows}
        return [{
            "slot": slot,
            "name": _plain(slots[slot].get("name")),
            "effect": _plain(slots[slot].get("description") or slots[slot].get("dynamicDescription")),
            "source": url,
            "version": version,
        } for slot in SLOTS if slot in slots]
