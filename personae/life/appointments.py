"""与聊天里的人的约定：提议、答复、排进当天、准时赴约。

日程里只写“和人有约”。约了谁、做什么只有那个聊天看得到。
"""

from datetime import date, datetime, timedelta
from typing import List, Literal, Optional

from ..models import Appointment, Block, DaySketch, Event, Loose, Meeting, stamp
from ..store import Store
from .clock import LifeClock, parse_clock

MAX_AHEAD = timedelta(days=14)
SHORTEST = timedelta(minutes=15)
LONGEST = timedelta(hours=12)
HEADS_UP = timedelta(minutes=10)
BLOCK_TITLE = "和人有约"


class DateDraft(Loose):
    activity: str
    day: date
    start: str
    end: str
    meeting: Meeting = "online"


DATE_FORMAT = '{"activity": "一起做什么", "day": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "meeting": "online"}'


class Appointments:
    def __init__(self, store: Store, clock: LifeClock) -> None:
        self._store = store
        self._clock = clock

    def span(self, draft: DateDraft) -> tuple[datetime, datetime]:
        """day 是日历上的日期；过了零点的钟点仍按那一天算，结束早于开始则顺延到次日。"""
        start = datetime.combine(draft.day, parse_clock(draft.start), self._clock.zone)
        end = datetime.combine(draft.day, parse_clock(draft.end), self._clock.zone)
        return start, end if end > start else end + timedelta(days=1)

    def live(self, persona_id: str, stream_id: str = "") -> List[Appointment]:
        return [item for item in self._store.all(Appointment, persona_id)
                if item.status in ("proposed", "agreed", "ongoing") and stream_id in ("", item.stream_id)]

    def problems(self, persona_id: str, draft: DateDraft, now: datetime, ignore: str = "") -> List[str]:
        try:
            start, end = self.span(draft)
        except ValueError as error:
            return [str(error)]
        found: List[str] = []
        if not draft.activity:
            found.append("要写清一起做什么")
        if start < now - timedelta(minutes=5):
            found.append("约的时间已经过去了")
        if start > now + MAX_AHEAD:
            found.append("最多约到两周以内")
        if not SHORTEST <= end - start <= LONGEST:
            found.append("时长要在 15 分钟到 12 小时之间")
        return found or self.clashes(persona_id, start, end, now, ignore)

    def clashes(self, persona_id: str, start: datetime, end: datetime, now: datetime, ignore: str = "") -> List[str]:
        """与自己的安排是否冲突。可以随时放下的事不算。"""
        found: List[str] = []
        for item in self.live(persona_id):
            if item.id != ignore and item.status != "proposed" and item.start < end and start < item.end:
                found.append("那段时间已经和人有约了")
        busy = {event.block_id for event in self._store.all(Event, persona_id, since=stamp(now - timedelta(days=1)))
                if not event.is_over()}
        for block in self._store.all(Block, persona_id, since=stamp(now - timedelta(days=1)), until=stamp(end)):
            if block.status not in ("sketched", "ongoing") or block.end <= start or block.appointment_id:
                continue
            hours = f"{self._clock.show(block.start)}–{self._clock.show(block.end)}"
            if block.kind == "sleep":
                found.append(f"{hours} 你在睡觉")
            elif block.commitment >= 2 or block.id in busy:
                found.append(f"{hours} 你要{block.title}，走不开")
        return found

    def add(self, persona_id: str, stream_id: str, draft: DateDraft, now: datetime, *,
            proposed_by: Literal["bot", "user"]) -> Appointment:
        """机器人提议的等对方答复；对方提议而机器人答应的，当场就算定下。"""
        found = self.problems(persona_id, draft, now)
        if found:
            raise ValueError("；".join(found))
        start, end = self.span(draft)
        made = self._store.put(Appointment(
            persona_id=persona_id, stream_id=stream_id, activity=draft.activity, start=start, end=end, meeting=draft.meeting,
            proposed_by=proposed_by, status="agreed" if proposed_by == "user" else "proposed"))
        if made.status == "agreed":
            self.place(made, now)
        return made

    def accept(self, item: Appointment, now: datetime, moved: Optional[DateDraft] = None) -> Appointment:
        draft = moved or DateDraft(activity=item.activity, day=item.start.astimezone(self._clock.zone).date(),
                                   start=self._clock.show(item.start), end=self._clock.show(item.end), meeting=item.meeting)
        found = self.problems(item.persona_id, draft, now, ignore=item.id)
        if found:
            raise ValueError("；".join(found))
        self.unplace(item)
        item.activity, item.meeting = draft.activity, draft.meeting
        item.start, item.end = self.span(draft)
        item.status = "agreed"
        self._store.put(item)
        self.place(item, now)
        return item

    def decline(self, item: Appointment) -> None:
        self.unplace(item)
        item.status = "declined"
        self._store.put(item)

    # ------------------------------------------------ 排进当天

    def unplace(self, item: Appointment) -> None:
        """从日程里拿掉，空出来的时间随便待着。"""
        block = self._store.get(Block, item.block_id) if item.block_id else None
        if block is not None and block.status in ("sketched", "ongoing"):
            block.appointment_id, block.title, block.intention = "", "没有安排", "原本的约没有了，随便待着"
            block.kind, block.commitment, block.now_line = "rest", 0, ""
            self._store.put(block)
        item.block_id = ""

    def place(self, item: Appointment, now: datetime) -> bool:
        """在已经排好的日子里让出这段时间。那天还没排时返回 False，等排好再来。"""
        day = self._clock.day_of(item.start)
        sketched = any(sketch.day == day for sketch in self._store.all(DaySketch, item.persona_id, since=day.isoformat()))
        start = max(item.start, now.replace(second=0, microsecond=0))
        if not sketched or start >= item.end:
            return False
        day_start, day_end = self._clock.bounds(day)
        end = min(item.end, day_end)
        with self._store.transaction():
            for block in self._store.all(Block, item.persona_id, since=stamp(day_start), until=stamp(day_end)):
                if block.status not in ("sketched", "ongoing") or block.end <= start or block.start >= end:
                    continue
                if block.end > end:
                    self._store.put(block.model_copy(update={"id": "", "start": end, "status": "sketched", "now_line": "", "story": None}))
                if block.start < start:
                    block.end = start
                    self._store.put(block)
                else:
                    self._store.delete(block)
            made = self._store.put(Block(
                persona_id=item.persona_id, day=day, start=start, end=end, kind="social", title=BLOCK_TITLE,
                intention="赴一个约", place_kind="线上" if item.meeting == "online" else "街上", commitment=2, attention="free",
                now_line="正在赴约", appointment_id=item.id))
            item.block_id = made.id
            self._store.put(item)
        return True

    def describe(self, item: Appointment) -> str:
        zone = self._clock.zone
        start = item.start.astimezone(zone)
        where = "线上" if item.meeting == "online" else "在故事里见面"
        return f"{start.month} 月 {start.day} 日 {self._clock.show(start)}–{self._clock.show(item.end)} {item.activity}（{where}）"
