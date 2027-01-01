"""生活引擎：每半分钟看一眼时间，让草稿里的一天逐段变成真的。

需要模型的步骤都在后台单线进行，时间推进与“是否在看手机”不会被它们拖住。
"""

from datetime import datetime, timedelta
from random import Random
from typing import Any, Callable, Coroutine, Dict, List, Optional

import asyncio
import logging

from ..chat.absence import Absence
from ..chat.bonds import Bonds
from ..chat.injection import current_block
from ..chat.outreach import Impulse, Outreach
from ..llm import ModelError, Models
from ..models import BasicProfile, Block, Bond, DaySketch, Event, Friend, LongPlan, Persona, PeriodRecord, Photo, stamp
from ..oracle.caster import cast
from ..oracle.interpreter import Scene, read
from ..photos import PhotoStudio
from ..store import Store
from .clock import LifeClock, time_of_day
from .compactor import Compactor
from .context import LifeContext, gather
from .day_planner import DayPlanner
from .plans import Plans
from .retention import RECENT_KEPT
from .weaver import Weaver

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")

TICK_SECONDS = 30
RETRY_AFTER = timedelta(minutes=10)
SHORTEST_STORY = timedelta(minutes=25)


class LifeEngine:
    def __init__(self, store: Store, models: Models, clock: LifeClock, plans: Plans, photos: PhotoStudio,
                 absence: Absence, bonds: Bonds, outreach: Outreach, settings: Callable[[], Any], rng: Optional[Random] = None) -> None:
        self._store = store
        self._models = models
        self._clock = clock
        self._plans = plans
        self._photos = photos
        self._absence = absence
        self._bonds = bonds
        self._outreach = outreach
        self._settings = settings
        self._rng = rng
        self._planner = DayPlanner(models, clock, plans)
        self._weaver = Weaver(models, clock, plans)
        self._compactor = Compactor(store, models, clock, lambda: clock.day_of(clock.now()))
        self._work: Dict[str, "asyncio.Task[None]"] = {}
        self._retry_at: Dict[str, datetime] = {}
        self._loop: Optional["asyncio.Task[None]"] = None

    # ------------------------------------------------ 循环

    def start(self) -> None:
        # 上次没洗完的照片重新排队。
        persona = self._store.active_persona()
        if persona is not None:
            for photo in self._store.all(Photo, persona.id):
                if photo.status == "generating":
                    photo.status = "waiting"
                    self._store.put(photo)
        self._loop = asyncio.create_task(self._run(), name="personae:life")

    async def stop(self) -> None:
        tasks = [task for task in (self._loop, *self._work.values()) if task is not None and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._work.clear()
        self._loop = None

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                logger.error("生活引擎这一刻出错了", exc_info=True)
            await asyncio.sleep(TICK_SECONDS)

    def _spawn(self, key: str, work: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """同一件事不重复做；失败后隔一阵再试。"""
        task = self._work.get(key)
        if task is not None and not task.done():
            return
        if self._clock.now() < self._retry_at.get(key, datetime.min.replace(tzinfo=self._clock.zone)):
            return
        self._work[key] = asyncio.create_task(self._guard(key, work), name=f"personae:{key}")

    async def _guard(self, key: str, work: Callable[[], Coroutine[Any, Any, None]]) -> None:
        try:
            await work()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self._retry_at[key] = self._clock.now() + RETRY_AFTER
            logger.error("%s 没有做成，十分钟后再试：%s", key, error, exc_info=not isinstance(error, ModelError))
            self._store.set_fact("", "life_error", {"at": self._clock.now().isoformat(), "what": key, "error": str(error)})
        else:
            self._retry_at.pop(key, None)
            failed = self._store.fact("", "life_error")
            if failed and failed["what"] == key:
                self._store.set_fact("", "life_error", None)
        finally:
            self._work.pop(key, None)

    async def drain(self) -> None:
        """等所有后台步骤做完，包括它们引出的后续。"""
        while self._work:
            await asyncio.gather(*self._work.values(), return_exceptions=True)

    async def tick(self) -> None:
        now = self._clock.now()
        persona = self._store.active_persona()
        if persona is None:
            await self._absence.update(now, None)
            return
        day = self._clock.day_of(now)
        self._plans.refresh(persona.id, day)
        blocks: List[Block] = []
        if self._sketch_of(persona.id, day) is None:
            self._spawn("排出新的一天", lambda: self._new_day(persona.id))
        else:
            blocks = self._blocks(persona.id, now)
            self._advance(persona, blocks, now)
        self._develop_photos(persona, now)
        await self._absence.update(now, current_block(blocks, now))
        await self._outreach.keep_dates(persona, now)
        for bond in self._bonds.welcome(persona.id):
            if self._bonds.due(bond, now):
                self._spawn(f"了解 {bond.stream_id}", lambda due=bond: self._observe(persona, due))
        if self._outreach.ready(persona, now):
            self._spawn("想找人说话", lambda: self._outreach.run(persona, lambda: self.context(persona)))

    async def _observe(self, persona: Persona, bond: Bond) -> None:
        await self._bonds.observe(persona, bond, self._clock.now())

    def _sketch_of(self, persona_id: str, day: Any) -> Optional[DaySketch]:
        return next((item for item in self._store.all(DaySketch, persona_id, since=day.isoformat()) if item.day == day), None)

    def _blocks(self, persona_id: str, now: datetime) -> List[Block]:
        start, end = self._clock.bounds(self._clock.day_of(now))
        return self._store.all(Block, persona_id, since=stamp(start), until=stamp(end))

    def context(self, persona: Persona, now: Optional[datetime] = None) -> LifeContext:
        return gather(self._store, self._clock, self._plans, persona, now or self._clock.now())

    # ------------------------------------------------ 新的一天

    async def _new_day(self, persona_id: str) -> None:
        persona = self._store.need(Persona, persona_id)
        now = self._clock.now()
        today = self._clock.day_of(now)
        await self._close_past(persona, today)
        try:
            await self._compactor.fold(persona_id, persona.dossier.birth().year if persona.dossier else today.year)
        except ModelError as error:
            # 月、年归档晚一天做没有损失，原始日记都还在。
            logger.warning("归档推迟到明天：%s", error)
        now = self._clock.now()
        today = self._clock.day_of(now)
        begin = now.replace(second=0, microsecond=0)
        sketch, blocks, new_plans = await self._planner.sketch(self.context(persona, now), begin)
        with self._store.transaction():
            self._store.put(sketch)
            for block in blocks:
                self._store.put(block)
            for plan in new_plans:
                # 两个新念头可能彼此撞期，后一个作罢。
                if not self._plans.problems(persona_id, plan, today):
                    self._plans.add(persona_id, plan, today, "planner")

    async def _close_past(self, persona: Persona, today: Any) -> None:
        days = self._store.all(DaySketch, persona.id, until=today.isoformat())
        for sketch in days:
            if sketch.closed:
                continue
            _start, end = self._clock.bounds(sketch.day)
            for block in self._store.all(Block, persona.id, since=stamp(_start), until=stamp(end)):
                self._finish_block(persona.id, block)
            last_moment = end - timedelta(seconds=1)
            await self._compactor.close_day(self.context(persona, last_moment))
            sketch.closed = True
            self._store.put(sketch)
        if days:
            gap_start = days[-1].day + timedelta(days=1)
            covered = [item for item in self._store.all(PeriodRecord, persona.id, since=gap_start.isoformat())
                       if item.level == "gap"]
            if covered:
                gap_start = covered[-1].end + timedelta(days=1)
            if gap_start < today:
                await self._compactor.fill_gap(self.context(persona), gap_start, today - timedelta(days=1))

    async def replan(self, persona_id: str) -> None:
        """丢掉今天剩下的草稿，从此刻重新排。已经发生的不动。"""
        now = self._clock.now()
        sketch = self._sketch_of(persona_id, self._clock.day_of(now))
        with self._store.transaction():
            for block in self._blocks(persona_id, now):
                if block.status == "sketched" or block.appointment_id:
                    # 约好的事不会丢：新的一天排好后会重新让出时间。
                    self._store.delete(block)
                elif block.status == "ongoing":
                    block.end = max(now.replace(second=0, microsecond=0), block.start + timedelta(minutes=1))
                    self._finish_block(persona_id, block)
            if sketch is not None:
                self._store.delete(sketch)
        self._retry_at.pop("排出新的一天", None)

    # ------------------------------------------------ 一段一段地过

    def _advance(self, persona: Persona, blocks: List[Block], now: datetime) -> None:
        for block in blocks:
            if block.status in ("sketched", "ongoing") and block.end <= now:
                self._finish_block(persona.id, block)
            elif block.status == "sketched" and block.start <= now:
                if self._planner.needs_settling(block):
                    self._spawn(f"落实 {block.id}", lambda block_id=block.id: self._settle(persona.id, block_id))
                else:
                    block.status = "ongoing"
                    block.now_line = block.now_line or block.intention
                    block.story = False
                    self._store.put(block)

    async def _settle(self, persona_id: str, block_id: str) -> None:
        persona = self._store.need(Persona, persona_id)
        context = self.context(persona)
        block = next((item for item in context.blocks if item.id == block_id), None)
        if block is None or block.status != "sketched":
            return
        following = next((item for item in context.blocks
                          if item.start >= block.end and item.status == "sketched" and not item.fixed and not item.appointment_id), None)
        adjacent = following if following is not None and following.start == block.end else None
        people = await self._bonds.presence(persona_id, context.now)
        try:
            settled = await self._planner.settle(
                context, block, adjacent, stories_left=self._stories_left(context),
                days_since_story=self._days_since_story(context), people=people)
        except ModelError as error:
            logger.warning("「%s」照草稿过：%s", block.title, error)
            settled = None
        fresh = self._store.get(Block, block_id)
        if fresh is None or fresh.status != "sketched":
            return
        fresh.status = "ongoing"
        if settled is None:
            fresh.now_line, fresh.story, fresh.story_note = fresh.intention, False, "没能落实，照草稿过"
            self._store.put(fresh)
            return
        new_end = self._clock.end_at(fresh.day, settled.end) if settled.end else fresh.end
        neighbour = self._store.get(Block, adjacent.id) if adjacent is not None else None
        with self._store.transaction():
            if new_end != fresh.end:
                if neighbour is not None and neighbour.status == "sketched":
                    neighbour.start = new_end
                    self._store.put(neighbour)
                    fresh.end = new_end
                elif new_end < fresh.end:
                    self._store.put(Block(persona_id=persona_id, day=fresh.day, start=new_end, end=fresh.end, kind="rest",
                                          title="没有安排", intention="随便待着"))
                    fresh.end = new_end
            for name in ("title", "now_line", "place", "place_kind", "company", "company_mode", "attention", "story"):
                setattr(fresh, name, getattr(settled, name))
            fresh.story_note = settled.story_reason
            self._store.put(fresh)
        if settled.reach_out is not None and settled.reach_out.want and settled.reach_out.thought:
            self._outreach.feel(Impulse(settled.reach_out.kind, settled.reach_out.thought, settled.reach_out.want, self._clock.now()))
        if fresh.story:
            await self._tell_fortune(persona, fresh)

    def _stories_left(self, context: LifeContext) -> int:
        return max(0, self._settings().life.max_stories_per_day - len(context.events))

    def _days_since_story(self, context: LifeContext) -> int:
        latest = self._store.all(Event, context.persona.id, last=1)
        return (context.day - latest[0].day).days if latest else 99

    async def _tell_fortune(self, persona: Persona, block: Block) -> None:
        """抽牌 → 陌生人解牌 → 织进生活。"""
        settings = self._settings()
        now = self._clock.now()
        if block.end - now < SHORTEST_STORY or persona.dossier is None:
            block.story, block.story_note = False, "剩下的时间太短，来不及发生什么"
            self._store.put(block)
            return
        drawn = cast(self._rng)
        scene = Scene(time_of_day=time_of_day(now), place_kind=block.place_kind, accompanied=bool(block.company),
                      minutes=round((block.end - now).total_seconds() / 60))
        try:
            seed = await read(self._models, drawn, BasicProfile.of(persona.dossier, block.day), scene,
                              taboos=persona.dossier.taboos, intensity=settings.life.intensity,
                              temperature=settings.models.interpreter_temperature)
            woven = await self._weaver.weave(self.context(persona), block, drawn, seed,
                                             allow_irreversible=settings.life.allow_irreversible,
                                             max_photos=self._photos.max_photos())
        except ModelError as error:
            logger.warning("「%s」里的事没有成形：%s", block.title, error)
            fresh = self._store.need(Block, block.id)
            fresh.story, fresh.story_note = False, f"没有成形：{error}"
            self._store.put(fresh)
            return
        fresh = self._store.get(Block, block.id)
        # 这段时间里若被人留住，这件事就从没发生过。
        if fresh is None or fresh.status != "ongoing":
            return
        with self._store.transaction():
            self._store.put(woven.event)
            for photo in woven.photos:
                self._store.put(photo)

    def _finish_block(self, persona_id: str, block: Block) -> None:
        if block.status in ("done", "cancelled", "missed"):
            return
        # 一直没被落实过，说明那段时间 MaiBot 没在运行。
        slipped = self._planner.needs_settling(block) or bool(block.appointment_id)
        block.status = "done" if block.status == "ongoing" or not slipped else "missed"
        with self._store.transaction():
            self._store.put(block)
            if block.status == "missed":
                return
            met = set(block.company)
            start, end = self._clock.bounds(block.day)
            for event in self._store.all(Event, persona_id, since=stamp(start), until=stamp(end)):
                if event.block_id == block.id:
                    met |= {person.friend_id for person in event.participants}
                    if not event.is_over():
                        self._finish_event(event)
            for friend_id in met:
                friend = self._store.get(Friend, friend_id)
                if friend is not None:
                    friend.last_contact = block.day
                    self._store.put(friend)

    def _finish_event(self, event: Event) -> None:
        """事情到这里才算完：这时亲近度才变，约下的事才算数。"""
        event.status = "happened"
        self._store.put(event)
        for change in event.closeness:
            friend = self._store.get(Friend, change.friend_id)
            if friend is None:
                continue
            friend.closeness = max(0, min(100, friend.closeness + change.delta))
            if change.why:
                friend.recent = [*friend.recent, f"{event.day.isoformat()} {change.why}"][-RECENT_KEPT:]
            self._store.put(friend)
        for draft in event.plan_drafts:
            if self._plans.problems(event.persona_id, draft, event.day):
                continue
            plan: LongPlan = self._plans.add(event.persona_id, draft, event.day, "story")
            logger.info("因「%s」定下了新计划：%s", event.title, plan.title)

    def _develop_photos(self, persona: Persona, now: datetime) -> None:
        if not self._photos.enabled:
            return
        for photo in self._store.all(Photo, persona.id, since=stamp(now - timedelta(days=2))):
            if photo.status == "waiting" and photo.taken_at <= now:
                self._spawn("洗照片", lambda photo_id=photo.id: self._photos.develop(photo_id))
                return
