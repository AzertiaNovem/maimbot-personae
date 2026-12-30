"""归档：一天 → 一个月 → 一年。写成的年度记录与访谈写出的格式相同，日后一样回忆。"""

from datetime import date, timedelta
from typing import Callable, Dict, List

import logging

from pydantic import Field

from ..llm import ModelError, Models
from ..models import Friend, LifeMoment, Loose, PeriodRecord, YearRecord
from ..prompts import JSON_ONLY, bullet
from ..store import Store
from .clock import LifeClock, day_label
from .context import LifeContext, so_far
from .retention import RECENT_KEPT

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")

_FAITHFUL = """- 只写材料里有的事，不补充、不推测、不评价。
- 用第三人称，平实，保留人名、地名和最具体的细节。"""


class DayDigest(Loose):
    title: str
    summary: str = Field(min_length=10)
    highlights: List[str] = Field(default_factory=list, max_length=5)
    friend_notes: Dict[str, str] = Field(default_factory=dict)


class GapDigest(Loose):
    title: str = ""
    summary: str = Field(min_length=10)


class MonthDigest(Loose):
    title: str
    summary: str = Field(min_length=20)
    highlights: List[str] = Field(default_factory=list, max_length=8)


class YearDigest(Loose):
    title: str
    place: str = ""
    summary: str = Field(min_length=40)
    moments: List[LifeMoment] = Field(min_length=1)
    open_threads: List[str] = Field(default_factory=list)


class Compactor:
    def __init__(self, store: Store, models: Models, clock: LifeClock, today: Callable[[], date]) -> None:
        self._store = store
        self._models = models
        self._clock = clock
        self._today = today

    async def close_day(self, context: LifeContext) -> PeriodRecord:
        """context 是那一天结束时的全貌。"""
        facts = so_far(context, self._clock)
        outlines = [f"{event.called()}：{event.outline}" for event in context.events if event.is_over()]
        system = f"""把一天的流水整理成日记式的概述。
{_FAITHFUL}
- summary 不超过 150 字。highlights 是日后还会想起来的瞬间，0 到 5 条。
- friend_notes：当天有来往的朋友，键是朋友 id，值是一句近况。没有就是空对象。
{JSON_ONLY}
格式：{{"title": "", "summary": "", "highlights": [""], "friend_notes": {{"friend_x": ""}}}}"""
        user = f"""{context.dossier.name}，{day_label(context.day)}，在{context.here()}。
流水：
{chr(10).join(facts) or '（没有记录）'}
当天的事：
{bullet(outlines)}
朋友：
{bullet(f'[{friend.id}] {friend.name}' for friend in context.friends.values())}"""

        def check(digest: DayDigest) -> List[str]:
            return [f"friend_notes 里没有这位朋友：{key}" for key in digest.friend_notes if key not in context.friends]

        try:
            digest = await self._models.structured("compactor", system, user, DayDigest, check=check)
        except ModelError as error:
            # 归档失败不能让生活停在昨天。原始流水就是事实，照样存下。
            logger.warning("%s 的日记没有整理成，改存原始流水：%s", context.day, error)
            digest = DayDigest(title=day_label(context.day), highlights=[event.called() for event in context.events][:5],
                               summary="；".join(outlines or facts or ["这一天没有留下记录，平常地过去了"]))
        for friend_id, note in digest.friend_notes.items():
            friend = self._store.need(Friend, friend_id)
            friend.recent = [*friend.recent, f"{context.day.isoformat()} {note}"][-RECENT_KEPT:]
            self._store.put(friend)
        return self._store.put(PeriodRecord(
            persona_id=context.persona.id, level="day", start=context.day, end=context.day, title=digest.title,
            summary=digest.summary, highlights=digest.highlights))

    async def fill_gap(self, context: LifeContext, start: date, end: date) -> PeriodRecord:
        days = (end - start).days + 1
        system = f"""角色有 {days} 天没有留下记录。用一段话带过这些日子：照常生活，没有值得一提的事。
- 不写任何意外、冲突、新认识的人或重大决定。可以提到长期计划在此期间照常进行。不超过 100 字，第三人称。
{JSON_ONLY}
格式：{{"title": "", "summary": ""}}"""
        user = f"""{context.character()}

没有记录的日子：{start.isoformat()} 至 {end.isoformat()}
此前：
{bullet(context.recent_lines)}
长期计划：
{bullet(context.plan_lines)}"""
        try:
            digest = await self._models.structured("compactor", system, user, GapDigest)
        except ModelError as error:
            logger.warning("%s 至 %s 的空白没有补成：%s", start, end, error)
            digest = GapDigest(summary=f"{start.isoformat()} 到 {end.isoformat()}，日子照常过去，没有特别的记录。")
        return self._store.put(PeriodRecord(persona_id=context.persona.id, level="gap", start=start, end=end,
                                            title=digest.title, summary=digest.summary))

    async def fold(self, persona_id: str, birth_year: int) -> None:
        """把已经过完的月份和年份各自并成一条。"""
        today = self._today()
        await self._fold_months(persona_id, today.replace(day=1))
        await self._fold_years(persona_id, today.year, birth_year)

    async def _fold_months(self, persona_id: str, this_month: date) -> None:
        pending: Dict[date, List[PeriodRecord]] = {}
        for record in self._store.all(PeriodRecord, persona_id, until=this_month.isoformat()):
            if record.level != "month" and not record.folded:
                pending.setdefault(record.start.replace(day=1), []).append(record)
        for month, records in pending.items():
            system = f"""把一个月的日记并成一段。
{_FAITHFUL}
- summary 300 字以内，按事情讲，不按日期逐条罗列；重复的日常一句带过，具体的事留住细节。
- highlights 是这个月最该记住的 3 到 8 件事，每条带日期。
{JSON_ONLY}
格式：{{"title": "", "summary": "", "highlights": [""]}}"""
            user = "\n".join(
                f"{record.start.isoformat()} {record.title}：{record.summary} {'／'.join(record.highlights)}" for record in records)
            digest = await self._models.structured("compactor", system, user, MonthDigest)
            following = (month + timedelta(days=32)).replace(day=1)
            with self._store.transaction():
                self._store.put(PeriodRecord(
                    persona_id=persona_id, level="month", start=month, end=following - timedelta(days=1),
                    title=f"{month.year} 年 {month.month} 月｜{digest.title}", summary=digest.summary,
                    highlights=digest.highlights))
                for record in records:
                    record.folded = True
                    self._store.put(record)

    async def _fold_years(self, persona_id: str, this_year: int, birth_year: int) -> None:
        pending: Dict[int, List[PeriodRecord]] = {}
        for record in self._store.all(PeriodRecord, persona_id, until=date(this_year, 1, 1).isoformat()):
            if record.level == "month" and not record.folded:
                pending.setdefault(record.start.year, []).append(record)
        for year, records in pending.items():
            existing = next((item for item in self._store.all(YearRecord, persona_id)
                             if item.start_year <= year <= item.end_year), None)
            earlier = (f"这一年前半段已有的记录：{existing.summary}\n"
                       + bullet(f"{item.when}：{item.did}；{item.underwent}（{item.detail}）" for item in existing.moments)
                       if existing else "")
            system = f"""把一整年并成一份年度记录，作为角色日后回忆的依据。
{_FAITHFUL}
- 已有的前半段记录要保留进来，不得丢掉。
- moments 5 到 12 件，按时间先后。open_threads 是到年底还没有着落的事。
{JSON_ONLY}
格式：{{"title": "", "place": "", "summary": "300 字以内", "moments": [{{"when": "", "did": "", "underwent": "", "people": [""], "feeling": "", "detail": ""}}], "open_threads": [""]}}"""
            user = f"{year} 年\n{earlier}\n" + "\n".join(
                f"{record.title}：{record.summary} {'／'.join(record.highlights)}" for record in records)
            digest = await self._models.structured("compactor", system, user, YearDigest)
            with self._store.transaction():
                self._store.put(YearRecord(
                    id=existing.id if existing else "", persona_id=persona_id, start_year=year, end_year=year,
                    age_label=f"{year - birth_year} 岁", place=digest.place, title=digest.title,
                    summary=digest.summary, moments=digest.moments, open_threads=digest.open_threads, source="lived"))
                for record in records:
                    record.folded = True
                    self._store.put(record)
