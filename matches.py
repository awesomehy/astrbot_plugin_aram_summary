import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


DEFAULT_QUEUE = 2400
REMAKE_BELOW_SECONDS = 8 * 60
BEIJING = timezone(timedelta(hours=8))
BINDING = re.compile(r"([^#＃\x00-\x1f]{1,32})[#＃]([0-9]{1,12})(?:[ \t]+([^\s#＃]{1,24}))?")


def number(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        return int(value)
    return None


def label(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


@dataclass(frozen=True)
class RiotId:
    name: str
    tag: str

    def __str__(self):
        return f"{self.name}#{self.tag}"


def parse_binding(text):
    parsed = BINDING.fullmatch(text.strip())
    if not parsed or not parsed[1].strip():
        raise ValueError("riot_id")
    return RiotId(parsed[1].strip(), parsed[2]), parsed[3] or ""


@dataclass(frozen=True)
class Account:
    puuid: str
    area: str


@dataclass(frozen=True)
class Player:
    puuid: str
    team: int
    champion: str
    win: bool
    kills: int
    deaths: int
    assists: int
    damage: int | None
    tanking: int | None
    shielding: int | None
    healing: int | None
    tower_damage: int | None
    multikill: int | None
    champion_id: int | None = None
    nickname: str = ""
    augment_ids: tuple[int, ...] = ()
    item_ids: tuple[int, ...] = ()
    cc_seconds: int | None = None
    tower_kills: int | None = None
    time_dead: int | None = None
    kill_participation: float | None = None
    gold: int | None = None
    triple_kills: int | None = None
    quadra_kills: int | None = None
    penta_kills: int | None = None

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            return None
        puuid = raw.get("puuid")
        team = number(raw.get("teamId"))
        win = raw.get("win")
        kills, deaths, assists = (number(raw.get(field)) for field in ("kills", "deaths", "assists"))
        if not isinstance(puuid, str) or not puuid or not team or type(win) is not bool:
            return None
        if None in (kills, deaths, assists):
            return None
        champion_id = number(raw.get("championId"))
        champion = label(raw.get("championName"), 32) or (f"英雄 {champion_id}" if champion_id else "未知英雄")
        challenges = raw.get("challenges")
        involvement = challenges.get("killParticipation") if isinstance(challenges, dict) else None
        if type(involvement) not in (float, int) or not 0 <= involvement <= 1:
            involvement = None
        return cls(
            puuid, team, champion, win, kills, deaths, assists,
            number(raw.get("totalDamageDealtToChampions")),
            number(raw.get("totalDamageTaken")),
            number(raw.get("totalDamageShieldedOnTeammates")),
            number(raw.get("totalHealsOnTeammates")),
            number(raw.get("damageDealtToTurrets")),
            number(raw.get("largestMultiKill")),
            champion_id=champion_id,
            nickname=label(raw.get("riotIdGameName") or raw.get("riotIdName") or raw.get("summonerName"), 40),
            augment_ids=tuple(augment for i in range(1, 7) if (augment := number(raw.get(f"playerAugment{i}")))),
            item_ids=tuple(item for i in range(6) if (item := number(raw.get(f"item{i}")))),
            cc_seconds=number(raw.get("timeCCingOthers")),
            tower_kills=number(raw.get("turretKills")),
            time_dead=number(raw.get("totalTimeSpentDead")),
            kill_participation=involvement,
            gold=number(raw.get("goldEarned")),
            triple_kills=number(raw.get("tripleKills")),
            quadra_kills=number(raw.get("quadraKills")),
            penta_kills=number(raw.get("pentaKills")),
        )


@dataclass(frozen=True)
class Match:
    game_id: str
    queue: int
    ended_at: int
    duration: int | None
    players: tuple[Player, ...]
    game_version: str = ""
    team_totals: tuple[tuple[int, int | None, int | None], ...] = ()

    @property
    def is_remake(self):
        return self.duration is not None and self.duration < REMAKE_BELOW_SECONDS

    @property
    def complete(self):
        if len(self.players) != 10 or len({p.puuid for p in self.players}) != 10:
            return False
        teams = Counter((p.team, p.win) for p in self.players)
        return (
            len(teams) == 2 and list(teams.values()) == [5, 5]
            and len({team for team, _ in teams}) == 2
            and {win for _, win in teams} == {False, True}
        )

    @property
    def has_review_stats(self):
        return bool(self.players and self.game_version) and all(
            p.champion_id and p.damage is not None and p.augment_ids for p in self.players
        )

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise ValueError("match")
        row = raw.get("info", raw.get("json", raw))
        if not isinstance(row, dict):
            raise ValueError("match")
        game_id = number(row.get("gameId"))
        queue = number(row.get("queueId"))
        if not game_id or queue is None:
            raise ValueError("match")
        duration = number(row.get("gameDuration"))
        ended_at = number(row.get("gameEndTimestamp"))
        if not ended_at and duration is not None:
            started_at = number(row.get("gameStartTimestamp")) or number(row.get("gameCreation"))
            ended_at = started_at + duration * 1000 if started_at else None
        result = row.get("endOfGameResult")
        if not ended_at or (
            duration is not None and duration >= REMAKE_BELOW_SECONDS
            and result not in (None, "", "GameComplete")
        ):
            return None
        if not 10**12 <= ended_at < 10**13:
            raise ValueError("timestamp")
        participants = row.get("participants")
        if not isinstance(participants, list):
            participants = []
        players = tuple(player for item in participants if (player := Player.parse(item)) is not None)
        return cls(
            str(game_id), queue, ended_at, duration, players,
            label(row.get("gameVersion"), 32), _team_totals(row.get("teams")),
        )


def _team_totals(raw):
    totals = []
    for record in raw if isinstance(raw, list) else ():
        if not isinstance(record, dict) or not (team := number(record.get("teamId"))):
            continue
        objectives = record.get("objectives")
        if isinstance(objectives, dict):
            kills, towers = (objectives.get(kind) for kind in ("champion", "tower"))
            totals.append((
                team,
                number(kills.get("kills")) if isinstance(kills, dict) else None,
                number(towers.get("kills")) if isinstance(towers, dict) else None,
            ))
    return tuple(totals)


def _stat_text(amount):
    if amount >= 10000:
        return f"{amount / 10000:.1f} 万"
    return f"{amount:,}"


def _review(player, team):
    if player.multikill and player.multikill >= 3:
        return {3: "拿到三杀", 4: "拿到四杀", 5: "拿到五杀"}.get(player.multikill, "打出多杀")
    team_kills = sum(p.kills for p in team)
    involvement = player.kill_participation
    if involvement is None:
        involvement = (player.kills + player.assists) / team_kills if team_kills else 0
    metrics = (
        ("damage", "对英雄伤害"),
        ("shielding", "给队友套盾"),
        ("healing", "治疗队友"),
        ("tower_damage", "对塔伤害"),
        ("tanking", "承受伤害"),
        ("assists", "助攻"),
    )
    for field, title in metrics:
        value = getattr(player, field)
        others = [getattr(p, field) for p in team if p is not player]
        if value and all(other is not None and value > other for other in others):
            return f"{title} {_stat_text(value)}，队内第一"
    if involvement >= 0.7:
        return f"参团率 {involvement:.0%}"
    if not player.deaths:
        return "全局零阵亡"
    if player.damage is not None:
        return f"对英雄伤害 {_stat_text(player.damage)}"
    return f"参与 {player.kills + player.assists} 次击杀"


def render_review(match, bound, *, team_id=None):
    if team_id is not None:
        team = [player for player in match.players if player.team == team_id]
        lines = [f"【海克斯大乱斗｜{'胜利' if team[0].win else '战败'}】"]
        for player in sorted(team, key=lambda p: p.puuid not in bound):
            name = player.nickname or bound.get(player.puuid, "").split("#", 1)[0]
            member = f"{name}的" if name else ""
            lines.append(f"{member}{player.champion} {player.kills}/{player.deaths}/{player.assists} · {_review(player, team)}")
        return "\n".join(lines)
    ended = datetime.fromtimestamp(match.ended_at / 1000, BEIJING)
    minutes, seconds = divmod(match.duration, 60)
    lines = [f"海克斯大乱斗战报｜{ended:%m-%d %H:%M}｜{minutes}分{seconds:02d}秒"]
    for won in (True, False):
        team = [player for player in match.players if player.win == won]
        lines.append(f"{'胜方' if won else '负方'} · {sum(p.kills for p in team)} 击杀")
        for player in sorted(team, key=lambda p: p.puuid not in bound):
            member = f"【{bound[player.puuid]}】" if player.puuid in bound else ""
            lines.append(
                f"{member}{player.champion} {player.kills}/{player.deaths}/{player.assists}"
                f" · {_review(player, team)}"
            )
    return "\n".join(lines)
