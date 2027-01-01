"""挽留。去留由程序掷骰：模型被人好好央求几乎总会答应，那样角色就没有自己的生活了。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random, SystemRandom
from typing import List, Literal, Optional

from ..models import Appointment, Block, Event, Friend, Photo, StayDecision, stamp
from ..store import Store
from .clock import LifeClock

_BASE = (0.85, 0.60, 0.30, 0.08)
_URGENCY = (0.0, 0.10, 0.30)
EMERGENCY = 3
LOOK_AHEAD = timedelta(hours=3)
STAY_UP = timedelta(minutes=60)
RECENT_KEPT = 12


@dataclass(frozen=True)
class Verdict:
    verdict: Literal["stay", "go", "nothing_planned"]
    block: Optional[Block]
    first_time: bool = True


def odds(commitment: int, urgency: int, recent_stays: int, independence: int) -> float:
    if urgency >= EMERGENCY:
        return 1.0  # 有人真的出了事，不掷骰。
    value = _BASE[commitment] + _URGENCY[urgency] - 0.1 * min(recent_stays, 3) + (50 - independence) / 200
    return round(max(0.02, min(0.97, value)), 3)


class Retention:
    def __init__(self, store: Store, clock: LifeClock, rng: Optional[Random] = None) -> None:
        self._store = store
        self._clock = clock
        self._rng = rng or SystemRandom()

    @staticmethod
    def _in_question(blocks: List[Block], now: datetime, about: str) -> Optional[Block]:
        """正在商量的是哪一段：眼下这段，还是三小时内马上要去的那段。"""
        tied = [block for block in blocks
                if block.status in ("sketched", "ongoing") and not block.fixed and now < block.end
                and block.start <= now + LOOK_AHEAD
                and (block.attention != "free" or block.commitment > 0 or block.kind in ("sleep", "social", "duty", "travel"))]
        current = [block for block in tied if block.start <= now]
        upcoming = [block for block in tied if block.start > now]
        ordered = current + upcoming if about == "current" else upcoming + current
        return ordered[0] if ordered else None

    def decide(self, persona_id: str, stream_id: str, urgency: int, independence: int,
               about: Literal["current", "upcoming"] = "upcoming") -> Verdict:
        now = self._clock.now()
        start, end = self._clock.bounds(self._clock.day_of(now))
        blocks = self._store.all(Block, persona_id, since=stamp(start), until=stamp(end))
        # 与对方自己的约不算“要离开去做的事”。
        ours = {item.id for item in self._store.all(Appointment, persona_id) if item.stream_id == stream_id}
        block = self._in_question([item for item in blocks if item.appointment_id not in ours], now, about)
        if block is None:
            return Verdict("nothing_planned", None)
        urgency = max(0, min(EMERGENCY, urgency))
        week = self._store.all(StayDecision, persona_id, since=stamp(now - timedelta(days=7)))
        earlier = [item for item in week if item.block_id == block.id]
        # 同一段安排只掷一次，再三央求也不改；急事除外。
        if earlier and urgency < EMERGENCY:
            return Verdict(earlier[-1].verdict, block, first_time=False)
        chance = odds(block.commitment, urgency, sum(item.verdict == "stay" for item in week), independence)
        verdict: Literal["stay", "go"] = "stay" if self._rng.random() < chance else "go"
        with self._store.transaction():
            self._store.put(StayDecision(persona_id=persona_id, block_id=block.id, stream_id=stream_id,
                                         verdict=verdict, urgency=urgency, odds=chance, at=now))
            if verdict == "stay":
                self._stay(block, now)
        return Verdict(verdict, block)

    def _stay(self, block: Block, now: datetime) -> None:
        begins = max(now, block.start)
        filler = Block(persona_id=block.persona_id, day=block.day, start=begins, end=block.end, kind="rest",
                       title="留下来陪人聊天", now_line="没有出门，在跟人聊天", place_kind="家里", fixed=True)
        if block.kind == "sleep":
            filler.end = min(begins + STAY_UP, block.end)
            filler.title, filler.now_line = "晚点再睡", "本来该睡了，还在跟人聊天"
            block.start = filler.end
            block.status = "sketched"
            if block.start < block.end:
                self._store.put(block)
            else:
                self._store.delete(block)
            self._store.put(filler)
            return
        if block.status == "ongoing" and block.start < now:
            self._cut_events(block, now)
            block.end = now
            block.status = "done"
            block.note = "被人叫住，提前结束了"
        else:
            block.status = "cancelled"
            block.note = "有人留它，就没去"
        self._store.put(block)
        self._store.put(filler)
        if block.commitment > 0:
            for friend_id in block.company:
                friend = self._store.get(Friend, friend_id)
                if friend is None:
                    continue
                friend.closeness = max(0, friend.closeness - block.commitment)
                friend.recent = [*friend.recent, f"{block.day.isoformat()} 约好的「{block.title}」，{block.note}"][-RECENT_KEPT:]
                self._store.put(friend)

    def _cut_events(self, block: Block, now: datetime) -> None:
        """人走了，后面的片段就没有发生过。"""
        start, end = self._clock.bounds(block.day)
        for event in self._store.all(Event, block.persona_id, since=stamp(start), until=stamp(end)):
            if event.block_id != block.id or event.is_over():
                continue
            event.episodes = event.revealed(now)
            event.outline = "".join(episode.text for episode in event.episodes)
            event.end = now
            event.status = "cut_short"
            event.closeness, event.plan_drafts = [], []
            self._store.put(event)
            kept = {photo_id for episode in event.episodes for photo_id in episode.photo_ids}
            for photo in self._store.all(Photo, block.persona_id, since=stamp(event.start)):
                if photo.event_id == event.id and photo.id not in kept:
                    photo.status = "dropped"
                    self._store.put(photo)
