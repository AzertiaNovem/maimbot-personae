"""排日程与织事共用的素材：角色、朋友、计划、近来的日子、今天到现在。"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List

from ..models import (
    Appointment, Block, Dossier, Event, Friend, Persona, PeriodRecord, YearRecord, stamp,
)
from ..prompts import bullet, dossier_text, friend_line
from ..store import Store
from .clock import LifeClock
from .plans import Plans, can_meet

LONELY_AFTER_DAYS = 7


@dataclass
class LifeContext:
    """某一刻的全貌。只读快照。"""

    persona: Persona
    dossier: Dossier
    now: datetime
    day: date
    friends: Dict[str, Friend]
    away_city: str
    companions: List[str]
    plan_lines: List[str]
    recent_lines: List[str]
    year_line: str
    busy_lines: List[str] = field(default_factory=list)
    blocks: List[Block] = field(default_factory=list)
    events: List[Event] = field(default_factory=list)

    def character(self) -> str:
        return dossier_text(self.dossier, self.day)

    def here(self) -> str:
        return self.away_city or self.dossier.city

    def reachable(self, friend_id: str) -> bool:
        friend = self.friends.get(friend_id)
        return friend is not None and (
            friend_id in self.companions or can_meet(friend, self.dossier.city, self.away_city))

    def friends_text(self) -> str:
        lines = []
        for friend in self.friends.values():
            line = friend_line(friend, self.day)
            if friend.recent:
                line += f"；近况：{friend.recent[-1]}"
            line += "；今天能当面见" if self.reachable(friend.id) else "；今天见不到面，只能线上联系"
            lines.append(line)
        return bullet(lines)

    def neglected(self) -> List[str]:
        return [friend.name for friend in self.friends.values()
                if friend.last_contact is None or (self.day - friend.last_contact).days >= LONELY_AFTER_DAYS]

    def names(self, ids: List[str]) -> str:
        return "、".join(self.friends[item].name for item in ids if item in self.friends)


def gather(store: Store, clock: LifeClock, plans: Plans, persona: Persona, now: datetime) -> LifeContext:
    if persona.dossier is None:
        raise ValueError("角色还没有档案")
    day = clock.day_of(now)
    start, end = clock.bounds(day)
    trip = plans.trip_on(persona.id, day)
    periods = store.all(PeriodRecord, persona.id, since=(day - timedelta(days=45)).isoformat())
    recent = [f"{item.start.isoformat()}：{item.summary}" for item in periods if item.level != "month"][-7:]
    recent = [f"{item.title or item.start.strftime('%Y-%m')}：{item.summary}"
              for item in periods if item.level == "month"][-1:] + recent
    years = store.all(YearRecord, persona.id, last=1)
    return LifeContext(
        persona=persona, dossier=persona.dossier, now=now, day=day,
        friends={friend.id: friend for friend in store.all(Friend, persona.id)},
        away_city=trip.city if trip else "", companions=trip.companions if trip else [],
        plan_lines=plans.describe(persona.id, day), recent_lines=recent,
        year_line=f"{years[0].label()}｜{years[0].title}：{years[0].summary}" if years else "",
        busy_lines=[f"{clock.show(item.start)}–{clock.show(item.end)} 已经和人有约，这段时间留空，不要安排别的"
                    for item in store.all(Appointment, persona.id, since=stamp(start), until=stamp(end))
                    if item.status in ("agreed", "ongoing")],
        blocks=store.all(Block, persona.id, since=stamp(start), until=stamp(end)),
        events=store.all(Event, persona.id, since=stamp(start), until=stamp(end)),
    )


def so_far(context: LifeContext, clock: LifeClock) -> List[str]:
    """今天到此刻为止真实发生过的事。还没到时刻的片段不会出现。"""
    lines: List[str] = []
    for block in context.blocks:
        if block.status not in ("ongoing", "done", "cancelled") or block.start > context.now:
            continue
        line = f"{clock.show(block.start)}–{clock.show(min(block.end, context.now))} {block.title}"
        if block.status == "cancelled":
            line += f"（没去成：{block.note}）"
        elif block.now_line:
            line += f"：{block.now_line}"
        lines.append(line)
        for event in context.events:
            if event.block_id == block.id:
                lines += [f"　{clock.show(episode.at)} {episode.title}：{episode.text}"
                          for episode in event.revealed(context.now)]
    return lines
