"""Select display facts and a featured player for an ARAM Mayhem settlement card."""

import re
from dataclasses import dataclass, replace
from math import exp
from typing import Literal

from .matches import label


_RANK_TAGS = (
    ("damage", "damage", "输出最高"),
    ("kills", "kills", "人头最多"),
    ("tower_kills", "towers", "拆塔最多"),
    ("assists", "assists", "助攻最多"),
    ("gold", "gold", "经济最多"),
)
_MULTIKILLS = ((3, "triple_kills", "三杀"), (4, "quadra_kills", "四杀"), (5, "penta_kills", "五杀"))
_TAG_FIELDS = ("damage", "kills", "assists", "gold", "tower_kills", "healing", "shielding", "tanking")

# Base weights from winer's published ARAM fit to observed WeGame scores.
# https://firlab.app/winer/rating
_SCORE_METRICS = (
    ("gold", 34, "累计获得 {:,} 金币"),
    ("deaths", 22, "阵亡 {:,} 次"),
    ("damage", 10, "输出 {:,}"),
    ("kills", 9, "拿到 {:,} 个人头"),
    ("assists", 9, "送出 {:,} 次助攻"),
    ("tanking", 9, "扛了 {:,} 点伤害"),
    ("cc_seconds", 1, "控了对手 {:,} 秒"),
    ("tower_damage", 1, "对塔打了 {:,} 点伤害"),
    ("protection", 1, "给队友提供了 {:,} 点治疗和护盾"),
)
_BONUS_FIELDS = {"tower_damage", "protection"}


@dataclass(frozen=True)
class SettlementTag:
    kind: str
    label: str
    value: int | None = None
    polarity: Literal["positive", "negative"] | None = None


@dataclass(frozen=True)
class SettlementPlayer:
    nickname: str
    champion: str
    champion_id: int | None
    damage: int | None
    damage_share: float | None
    kills: int
    deaths: int
    assists: int
    tower_kills: int | None
    gold: int | None
    multikill: int | None
    tags: tuple[SettlementTag, ...]
    score: float | None = None


@dataclass(frozen=True)
class Settlement:
    won: bool
    duration: int
    team_damage: int | None
    players: tuple[SettlementPlayer, ...]
    featured: SettlementPlayer
    reasons: tuple[str, ...]

    @property
    def reason(self):
        return "，".join(self.reasons) + "。"

    def prompt_facts(self):
        return {
            "role": "MVP" if self.won else "战犯",
            "nickname": self.featured.nickname,
            "champion": self.featured.champion,
            "reason_facts": list(self.reasons),
        }


def _rank_tags(player, team_values):
    for field, kind, title in _RANK_TAGS:
        values = team_values[field]
        value = getattr(player, field)
        if value and None not in values and value == max(values) and value != min(values):
            tied = "并列" if values.count(value) > 1 else ""
            yield SettlementTag(kind, f"{tied}{title}", value)


def _multikill_tags(player):
    for tier, field, title in _MULTIKILLS:
        count = getattr(player, field)
        kind = f"multikill{tier}"
        if count:
            yield SettlementTag(kind, title if count == 1 else f"{title} ×{count}", count)
        elif count is None and player.multikill == tier:
            yield SettlementTag(kind, title)


def _special_tags(player, team_values, damage_share):
    if sum(assists > player.assists for assists in team_values["assists"]) <= 1:
        heals, shields = team_values["healing"], team_values["shielding"]
        tanking = team_values["tanking"]
        best_protection = None
        if None not in heals and None not in shields:
            best_protection = max(heal + shield for heal, shield in zip(heals, shields, strict=True))
        leads_protection = best_protection and player.healing + player.shielding == best_protection
        leads_tanking = player.tanking and None not in tanking and player.tanking == max(tanking)
        if leads_protection or leads_tanking:
            yield SettlementTag("support", "默默奉献", polarity="positive")
    if (
        0 < player.kills == max(team_values["kills"])
        and damage_share is not None
        and damage_share < 0.20
    ):
        yield SettlementTag("cleanup", "K头狗", polarity="negative")
    if damage_share is not None and damage_share >= 0.30:
        yield SettlementTag("burst", "爆炸输出", polarity="positive")


def _player_row(player, assets, bound_names, team_values, team_damage, score):
    asset = assets.lookup("champion", player.champion_id) if assets is not None and player.champion_id else {}
    name = player.nickname or str(bound_names.get(player.puuid) or "")
    name = re.sub(r"[#＃][0-9]{1,12}$", "", label(name, 40)).strip()
    damage_share = player.damage / team_damage if team_damage and player.damage is not None else None
    icons = (*_rank_tags(player, team_values), *_multikill_tags(player))
    slogans = tuple(_special_tags(player, team_values, damage_share))
    if (
        player.win and damage_share is not None and damage_share < 0.12
        and not icons and all(tag.polarity != "positive" for tag in slogans)
    ):
        slogans += (SettlementTag("carried", "躺赢", polarity="negative"),)
    return SettlementPlayer(
        name or "未知玩家", asset.get("name") or player.champion, player.champion_id,
        player.damage, damage_share, player.kills, player.deaths, player.assists,
        player.tower_kills, player.gold, player.multikill, icons + slogans, score=score,
    )


def _reason(field, template, values, index):
    value = values[index]
    description = template.format(value)
    total = sum(values)
    if field == "damage" and total:
        description += f"（占全队 {value / total:.1%}）"
    if min(values) == max(values):
        return description
    if value == max(values):
        rank = "最高" if field in {"damage", "gold"} else "最多"
    elif value == min(values):
        rank = "最低" if field in {"damage", "gold"} else "最少"
    else:
        if (scaled := value * len(values)) != total:
            relation = "低于" if scaled < total else "高于"
            return f"{description}，{relation}队内均值"
        return description
    tied = "并列" if values.count(value) > 1 else ""
    return f"{description}，队内{tied}{rank}"


def _feature(match, allies):
    # Keep allies first so team selection and tie-breaking use settlement order.
    roster = (*allies, *(player for player in match.players if player.team != allies[0].team))
    size = len(allies)
    components = []
    base_weight = 0
    for field, weight, template in _SCORE_METRICS:
        if field == "protection":
            values = tuple(
                player.healing + player.shielding if None not in (player.healing, player.shielding) else None
                for player in roster
            )
        else:
            values = tuple(getattr(player, field) for player in roster)
        if None in values or (average := sum(values) / len(roster)) < 1:
            continue
        ally_values = values[:size]
        if field == "deaths":
            ratios = tuple((average + 1) / (value + 1) for value in ally_values)
        else:
            ratios = tuple(value / average for value in ally_values)
        adjustments = tuple(weight * (min(ratio, 3) - 1) for ratio in ratios)
        if field in _BONUS_FIELDS:
            adjustments = tuple(max(0, value) for value in adjustments)
        else:
            base_weight += weight
        components.append((field, template, ally_values, adjustments))

    if not base_weight:
        return 0, ("可比较的结算数据不足，按结算顺序选出",), (6.0,) * size
    totals = tuple(sum(values[index] for _, _, _, values in components) for index in range(size))
    # The logistic scale maps the all-average reference to 6.0 and preserves rank.
    scores = tuple(10 / (1 + (2 / 3) * exp(-4 * total / base_weight)) for total in totals)
    won = allies[0].win
    index = (max if won else min)(range(size), key=totals.__getitem__)
    direction = 1 if won else -1
    # Explain the player's standing among allies even when the whole team was
    # above or below the overall match baseline.
    ranked = sorted(
        (
            (direction * (adjustments[index] - sum(adjustments) / size), field, template, values)
            for field, template, values, adjustments in components
        ),
        key=lambda entry: entry[0],
        reverse=True,
    )
    reasons = tuple(
        _reason(field, template, values, index)
        for contribution, field, template, values in ranked
        if contribution > 0
    )[:2]
    return index, reasons or ("队内可比较的结算数据接近，按结算顺序选出",), scores


def build_settlement(match, team_id, assets=None, bound_names=None):
    """Use completed five-player team data and omit private account IDs from the card."""
    allies = tuple(player for player in match.players if player.team == team_id)
    if not match.complete or len(allies) != 5 or match.duration is None or match.is_remake:
        raise ValueError("settlement needs a completed non-remake match and five allies")
    team_values = {field: tuple(getattr(player, field) for player in allies) for field in _TAG_FIELDS}
    damage_values = team_values["damage"]
    team_damage = sum(damage_values) if None not in damage_values else None
    names = bound_names or {}
    won = allies[0].win
    featured, reasons, scores = _feature(match, allies)
    rows = [
        _player_row(player, assets, names, team_values, team_damage, score)
        for player, score in zip(allies, scores, strict=True)
    ]
    if not won:
        culprit = rows[featured]
        rows[featured] = replace(culprit, tags=culprit.tags + (SettlementTag("culprit", "战犯", polarity="negative"),))
    ordered = tuple(sorted(rows, key=lambda row: (row.damage is not None, row.damage or 0), reverse=True))
    return Settlement(won, match.duration, team_damage, ordered, rows[featured], reasons)
