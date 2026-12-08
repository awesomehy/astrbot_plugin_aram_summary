"""Prepare a compact, factual match review for the configured chat model."""

import json
import re
from dataclasses import dataclass
from pathlib import Path


MATCH_PLACEHOLDER = "{{MATCH_JSON}}"

DEFAULT_PROMPT = json.loads(
    Path(__file__).with_name("_conf_schema.json").read_text(encoding="utf-8")
)["review_prompt"]["default"]
SETTLEMENT_PROMPT = Path(__file__).with_name("settlement_prompt.txt").read_text(encoding="utf-8").strip()
SETTLEMENT_REASON_MARKER = "【结算图理由】"


@dataclass(frozen=True, slots=True)
class Review:
    text: str
    reason: str | None = None
    image: bytes | None = None


def append_settlement_prompt(prompt, facts):
    data = json.dumps(facts, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return f"{prompt}\n\n{SETTLEMENT_PROMPT}\n{data}"


def read_settlement_review(response):
    lines = response.splitlines()
    if not lines or not lines[-1].lstrip().startswith(SETTLEMENT_REASON_MARKER):
        return Review(response)
    text = "\n".join(lines[:-1]).strip()
    reason = lines[-1].lstrip().removeprefix(SETTLEMENT_REASON_MARKER).lstrip("：: ").strip()
    if not text:
        raise ValueError("海斗模型未生成点评正文")
    return Review(text, reason if 0 < len(reason) <= 88 else None)


def _statistics(player, team_kills):
    participation = player.kill_participation
    if participation is None and team_kills:
        involved = player.kills + player.assists
        if involved <= team_kills:
            participation = involved / team_kills
    statistics = {
        "击杀": player.kills,
        "阵亡": player.deaths,
        "助攻": player.assists,
        "参团率": participation,
        "对英雄伤害": player.damage,
        "承伤": player.tanking,
        "队友治疗": player.healing,
        "队友护盾": player.shielding,
        "对塔伤害": player.tower_damage,
        "亲手拆塔": player.tower_kills,
        "控制时间秒": player.cc_seconds,
        "阵亡时间秒": player.time_dead,
        "最大连杀数": player.multikill,
    }
    return {name: value for name, value in statistics.items() if value is not None}


_LOW_RANKS = {"阵亡", "对英雄伤害", "参团率", "对塔伤害"}
_RANKED_STATS = (
    "击杀", "阵亡", "助攻", "参团率", "对英雄伤害", "承伤", "队友治疗", "队友护盾",
    "对塔伤害", "亲手拆塔", "控制时间秒", "阵亡时间秒",
)


def _rank_facts(own, group, scope):
    facts = []
    for name in _RANKED_STATS:
        values = [stats.get(name) for stats in group]
        value = own.get(name)
        if value is None or None in values or min(values) == max(values):
            continue
        suffix = "最多" if value == max(values) else ""
        if name in _LOW_RANKS and value == min(values):
            suffix = "最少"
        if suffix:
            tied = "并列" if values.count(value) > 1 else ""
            facts.append(f"{name}{scope}{tied}{suffix}")
    return facts


def _lookup(assets, kind, asset_id):
    return assets.lookup(kind, asset_id) if assets is not None and asset_id else {}


def _augments(player, assets, snapshot, overall_rate):
    champion_stats = snapshot.hero_augments.get(str(player.champion_id), {}) if snapshot else {}
    catalog = snapshot.augments if snapshot else {}
    result = []
    for augment_id in player.augment_ids:
        stat = champion_stats.get(str(augment_id))
        label = _lookup(assets, "augment", augment_id)
        name = label.get("name") or catalog.get(str(augment_id), {}).get("name")
        if not name:
            continue
        row = {"name": name}
        if effect := label.get("effect"):
            row["effect"] = effect[:280]
        if stat and overall_rate is not None:
            row.update(
                games=stat["games"],
                win_rate_difference=round(stat["win_rate"] - overall_rate, 8),
                low_sample=stat.get("low_sample", False),
            )
        result.append(row)
    return result


def build_match_payload(match, team_id, assets=None, snapshot=None):
    """Select only public in-game display names and match review evidence."""
    allies = [player for player in match.players if player.team == team_id]
    if not match.complete or len(allies) != 5:
        raise ValueError("match must contain five allies and five opponents")

    kills_by_team = {
        team: sum(player.kills for player in match.players if player.team == team)
        for team in {player.team for player in match.players}
    }
    stats = {player.puuid: _statistics(player, kills_by_team[player.team]) for player in match.players}
    ally_stats = [stats[player.puuid] for player in allies]
    players = []
    for player in allies:
        own = stats[player.puuid]
        hero = snapshot.heroes.get(str(player.champion_id), {}) if snapshot else {}
        overall_rate = hero.get("win_rate")
        champion = _lookup(assets, "champion", player.champion_id).get("name")
        row = {
            "nickname": re.sub(r"[#＃][0-9]{1,12}$", "", player.nickname).strip(),
            "champion": champion or hero.get("name") or player.champion,
            "stats": own,
            "rank_facts": _rank_facts(own, ally_stats, "队内")
            + _rank_facts(own, stats.values(), "全场"),
            "augments": _augments(player, assets, snapshot, overall_rate),
        }
        if overall_rate is not None:
            row["champion_win_rate"] = overall_rate
        items = [_lookup(assets, "item", item_id).get("name") for item_id in player.item_ids]
        if names := [name for name in items if name]:
            row["items"] = names
        players.append(row)

    result = {"won": allies[0].win, "duration_seconds": match.duration, "players": players}
    totals = {team: (kills, towers) for team, kills, towers in match.team_totals}
    opponent = next(team for team in kills_by_team if team != team_id)
    if team_id in totals and opponent in totals:
        score = {
            label: {"我方": ally, "对方": enemy}
            for label, ally, enemy in zip(("击杀", "推塔"), totals[team_id], totals[opponent], strict=True)
            if ally is not None and enemy is not None
        }
        if score:
            result["score"] = score
    if snapshot:
        result["reference_stats"] = snapshot.reference
    return result


def render_prompt(template, payload):
    """Support the default insertion point and prompts configured without it."""
    text = (template or "").strip() or DEFAULT_PROMPT
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if MATCH_PLACEHOLDER in text:
        return text.replace(MATCH_PLACEHOLDER, data)
    return f"{text}\n\n【本局数据】\n{data}"
