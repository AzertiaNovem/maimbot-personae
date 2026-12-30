"""主动讲见闻。只把素材和意图交给 MaiBot，说不说、怎么说由它在聊天里决定。"""

from datetime import datetime, timedelta
from typing import Any, Callable, List, Optional

import logging

from ..life.clock import LifeClock, parse_clock
from ..models import Event, Persona, Photo, stamp
from ..store import Store
from .absence import Absence

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")

LIVE_WINDOW = timedelta(minutes=20)
STALE_AFTER = timedelta(hours=24)
WORTH_TELLING = 2


class Sharing:
    def __init__(self, ctx: Any, store: Store, clock: LifeClock, absence: Absence, settings: Callable[[], Any]) -> None:
        self._ctx = ctx
        self._store = store
        self._clock = clock
        self._absence = absence
        self._settings = settings

    def _quiet(self, now: datetime) -> bool:
        settings = self._settings().sharing
        start, end, clock = parse_clock(settings.quiet_start), parse_clock(settings.quiet_end), now.time()
        return start <= clock < end if start <= end else clock >= start or clock < end

    def _photos_settled(self, photo_ids: List[str]) -> bool:
        photos = [self._store.get(Photo, item) for item in photo_ids]
        return all(photo is None or photo.status in ("ready", "failed", "dropped") for photo in photos)

    def pick(self, persona: Persona, now: datetime) -> Optional[Event]:
        """挑一件现在值得讲、还没跟任何人提过的事。"""
        best: Optional[Event] = None
        for event in self._store.all(Event, persona.id, since=stamp(now - STALE_AFTER - timedelta(hours=12))):
            revealed = event.revealed(now)
            if event.offered or not revealed:
                continue
            if not self._photos_settled([photo for episode in revealed for photo in episode.photo_ids]):
                continue
            if event.is_over():
                fits = event.tell_worth >= WORTH_TELLING and now - event.end <= STALE_AFTER
            else:
                # 当场就忍不住想说的，不等事情结束。
                fits = revealed[-1].urge == 3 and now - revealed[-1].at <= LIVE_WINDOW
            if fits and (best is None or (event.tell_worth, event.end) > (best.tell_worth, best.end)):
                best = event
        return best

    async def tick(self, persona: Persona, now: datetime) -> None:
        settings = self._settings().sharing
        if not settings.stream_ids or self._absence.closed or self._quiet(now):
            return
        day = self._clock.day_of(now).isoformat()
        ledger = self._store.fact(persona.id, "share_ledger", {})
        if ledger.get("day") != day:
            ledger = {**ledger, "day": day, "count": 0}
        last = ledger.get("last")
        if ledger["count"] >= settings.daily_limit:
            return
        if last is not None and now.timestamp() - last < settings.min_gap_minutes * 60:
            return
        event = self.pick(persona, now)
        if event is None:
            return
        streams = ledger.get("streams", {})
        targets = [item for item in settings.stream_ids if not await self._unanswered(item, streams.get(item), now)]
        if not targets:
            return
        intent = self.intent(event, now)
        for stream_id in targets:
            result = await self._ctx.maisaka.proactive.trigger(
                stream_id=stream_id, intent=intent, reason="生活里刚发生的事", metadata={"event_id": event.id})
            if result.get("success"):
                streams[stream_id] = now.timestamp()
            else:
                logger.warning("见闻没有送达 %s：%s", stream_id, result.get("error"))
            event.offered.append(stream_id)
        self._store.put(event)
        ledger.update(count=ledger["count"] + 1, last=now.timestamp(), streams=streams)
        self._store.set_fact(persona.id, "share_ledger", ledger)

    async def _unanswered(self, stream_id: str, since: Optional[float], now: datetime) -> bool:
        """上次主动开口后对方还没回，就不再追着说。当时没开口的不算。"""
        if since is None:
            return False
        window = (stream_id, str(since), str(now.timestamp()))
        if await self._ctx.message.get_by_time_in_chat(*window, filter_mai=True):
            return False
        return bool(await self._ctx.message.get_by_time_in_chat(*window))

    def intent(self, event: Event, now: datetime) -> str:
        revealed = event.revealed(now)
        story = "\n".join(f"- {self._clock.show(item.at)} {item.title}：{item.text}" for item in revealed)
        photos = [photo for item in revealed for photo_id in item.photo_ids
                  if (photo := self._store.get(Photo, photo_id)) is not None and photo.status == "ready"]
        pictures = "".join(f"\n- {photo.id}：{photo.caption}" for photo in photos)
        when = "今天" if self._clock.day_of(now) == event.day else "昨天" if (self._clock.day_of(now) - event.day).days == 1 else "前两天"
        head = f"你{when}遇到一件事，想讲给对方听：{event.called()}。" if event.is_over() else \
            f"你正在经历一件事，忍不住想告诉对方：{event.called()}。后面会怎样你还不知道。"
        return (f"{head}\n{story}\n"
                + (f"你拍了照片，想给对方看就用 send_life_photo，填照片编号：{pictures}\n" if pictures else "")
                + "像平时聊天那样起个头，挑最有意思的一两处说，不要写成汇报，细节可以留着等对方问。"
                  "如果眼下的聊天气氛不合适，就不要说。")
