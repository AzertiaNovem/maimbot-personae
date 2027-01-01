"""WebUI 页面的数据与操作。参数统一为一段 JSON 文本，由这里的模型校验。"""

from datetime import date, datetime
from typing import Any, Callable, Dict, List, Literal, Optional

from pydantic import Field

from .chat.bonds import Bonds
from .chat.injection import current_block
from .chat.streams import Streams
from .genesis.builder import Builder
from .genesis.interview import (
    CORE_QUESTIONS, ask_next, collect_facts, compose_dossier, missing_answers, validate_birth,
)
from .jobs import Jobs, Progress
from .life.appointments import Appointments
from .life.clock import LifeClock
from .life.engine import LifeEngine
from .life.plans import Plans
from .llm import Models
from .models import (
    Appointment, Block, Bond, DaySketch, Dossier, Event, FollowUp, Friend, FriendSketch, LifeMoment, Loose, LongPlan,
    Meeting, Persona, PeriodRecord, Photo, PlanDraft, YearRecord, stamp,
)
from .photos import PhotoStudio
from .store import Store

EVENTS_PER_PAGE = 12


class PersonaRef(Loose):
    persona_id: str


class Reply(Loose):
    index: int = Field(ge=0)
    answer: str


class InterviewSave(PersonaRef):
    """追问只送来改动过的回答：访谈没有长度上限，而单次请求有 64 KiB 的限制。"""

    label: str = ""
    answers: Dict[str, str] = Field(default_factory=dict)
    replies: List[Reply] = Field(default_factory=list)


class NextQuestions(PersonaRef):
    insist: bool = False


class DossierSave(PersonaRef):
    """facts 单独送、只在改过时送：长访谈的事实可能很多，不必每次保存都带上。"""

    dossier: Dossier
    facts: Optional[List[str]] = None
    approve: bool = False


class YearSave(PersonaRef):
    id: str
    title: str = Field(min_length=1)
    place: str = ""
    summary: str = Field(min_length=1)
    moments: List[LifeMoment] = Field(default_factory=list)
    open_threads: List[str] = Field(default_factory=list)


class YearRewrite(PersonaRef):
    id: str
    wish: str = ""


class RecordRef(PersonaRef):
    id: str


class FriendSave(PersonaRef):
    friend: Friend


class FriendInvite(PersonaRef):
    sketch: FriendSketch


class PlanSave(PersonaRef):
    draft: PlanDraft


class BondSave(RecordRef):
    """只收用户能写的部分；从聊天里看出来的由观察更新。"""

    name: str = ""
    relation: str = ""
    notes: str = ""
    boundaries: str = ""
    tempo: Literal["自动", "很少", "偶尔", "经常", "随时"] = "自动"
    meeting: Meeting = "online"


class PageService:
    def __init__(self, ctx: Any, store: Store, models: Models, jobs: Jobs, clock: LifeClock, plans: Plans,
                 engine: LifeEngine, photos: PhotoStudio, bonds: Bonds, appointments: Appointments, streams: Streams,
                 conflicts: Callable[[], List[str]]) -> None:
        self._ctx = ctx
        self._store = store
        self._models = models
        self._jobs = jobs
        self._clock = clock
        self._plans = plans
        self._engine = engine
        self._photos = photos
        self._bonds = bonds
        self._appointments = appointments
        self._streams = streams
        self._conflicts = conflicts
        self._builder = Builder(store, models, self._today)

    def _today(self) -> date:
        return self._clock.now().date()

    def _idle(self, persona_id: str) -> Persona:
        """取出角色，并确认没有任务正在改写它。"""
        if self._jobs.busy(persona_id):
            raise ValueError("正在写这个角色的履历，请等它完成或先停止")
        return self._store.need(Persona, persona_id)

    # ------------------------------------------------ 总览

    def overview(self) -> Dict[str, Any]:
        active = self._store.active_persona()
        return {
            "active_id": active.id if active else "",
            "personas": [
                {"id": item.id, "label": item.label, "status": item.status, "dossier_approved": item.dossier_approved,
                 "has_dossier": item.dossier is not None, "job": self._jobs.status(item.id)}
                for item in self._store.personas()
            ],
            "conflicts": self._conflicts(),
            "life_error": self._store.fact("", "life_error"),
            "photos_enabled": self._photos.enabled,
        }

    async def create(self, label: str) -> Dict[str, Any]:
        current = await self._ctx.personality.get_current()
        texts = [current.get("personality"), current.get("behavior_style"), current.get("reply_style")]
        persona = self._store.put(Persona(
            label=label.strip() or current.get("name") or "新角色", created_at=self._clock.now(),
            host_persona="\n".join(text for text in texts if text)))
        return {"id": persona.id}

    async def remove(self, payload: str) -> Dict[str, Any]:
        ref = PersonaRef.model_validate_json(payload)
        await self._jobs.cancel(ref.persona_id)
        self._photos.forget(ref.persona_id)
        self._store.delete_persona(ref.persona_id)
        return {"ok": True}

    def activate(self, payload: str) -> Dict[str, Any]:
        ref = PersonaRef.model_validate_json(payload)
        self._idle(ref.persona_id)
        self._store.activate(ref.persona_id)
        return {"ok": True}

    def pause(self) -> Dict[str, Any]:
        """停止过日子，但保留全部记录。"""
        self._store.set_fact("", "active_persona", None)
        return {"ok": True}

    # ------------------------------------------------ 访谈

    def interview(self, persona_id: str) -> Dict[str, Any]:
        persona = self._store.need(Persona, persona_id)
        return {
            "questions": CORE_QUESTIONS, "label": persona.label, "answers": persona.answers,
            "host_persona": persona.host_persona, "status": persona.status,
            "follow_ups": [item.model_dump() for item in persona.follow_ups],
            "interview_over": persona.interview_over, "interview_note": persona.interview_note,
            "writing_started": self._writing_started(persona_id),
            "dossier": persona.dossier.model_dump() if persona.dossier else None,
            "dossier_approved": persona.dossier_approved, "job": self._jobs.status(persona_id),
        }

    def save_interview(self, payload: str) -> Dict[str, Any]:
        data = InterviewSave.model_validate_json(payload)
        persona = self._idle(data.persona_id)
        persona.label = data.label or data.answers.get("name", "") or persona.label
        persona.answers = data.answers
        for reply in data.replies:
            if reply.index >= len(persona.follow_ups):
                raise ValueError("这个问题已经不在了，请刷新页面")
            persona.follow_ups[reply.index].answer = reply.answer
        self._store.put(persona)
        return {"ok": True}

    def _writing_started(self, persona_id: str) -> bool:
        return self._builder.outline(persona_id) is not None

    def _still_interviewing(self, persona_id: str) -> Persona:
        persona = self._idle(persona_id)
        if self._writing_started(persona_id):
            raise ValueError("履历已经按现在的档案写下去了。想补充设定，请直接改档案、年表或朋友")
        self._require_answers(persona)
        return persona

    def start_follow_ups(self, payload: str) -> Dict[str, Any]:
        """问下一轮。没有轮数上限，停在哪里由采访者或作者决定。"""
        data = NextQuestions.model_validate_json(payload)
        persona = self._still_interviewing(data.persona_id)

        async def body(progress: Progress) -> None:
            progress.report("读你的回答，想接下来问什么", 0, 1)
            result = await ask_next(self._models, persona.answers, persona.follow_ups, persona.host_persona, data.insist)
            fresh = self._store.need(Persona, persona.id)
            number = fresh.follow_ups[-1].round + 1 if fresh.follow_ups else 1
            fresh.interview_over, fresh.interview_note = result.enough, result.note
            if not result.enough:
                fresh.follow_ups += [FollowUp(question=question, round=number) for question in result.questions]
            self._store.put(fresh)
            progress.report("想好了", 1, 1)

        return self._jobs.start(persona.id, "follow_ups", "访谈", body)

    def start_dossier(self, payload: str) -> Dict[str, Any]:
        persona = self._still_interviewing(PersonaRef.model_validate_json(payload).persona_id)

        async def body(progress: Progress) -> None:
            progress.report("整理角色档案", 0, 1)
            dossier = await compose_dossier(self._models, persona.answers, persona.follow_ups, persona.host_persona,
                                            self._today())
            dossier.facts = await collect_facts(
                self._models, persona.answers, persona.follow_ups,
                lambda done, total: progress.report("记下你说过的每件事", done + 1, total + 1))
            fresh = self._store.need(Persona, persona.id)
            fresh.dossier, fresh.dossier_approved = dossier, False
            self._store.put(fresh)
            progress.report("档案整理好了", 1, 1)

        return self._jobs.start(persona.id, "dossier", "整理角色档案", body)

    def _require_answers(self, persona: Persona) -> None:
        missing = missing_answers(persona.answers)
        if missing:
            raise ValueError(f"还有必答的问题没有回答：{'、'.join(missing)}")
        validate_birth(persona.answers, self._today())

    def save_dossier(self, payload: str) -> Dict[str, Any]:
        data = DossierSave.model_validate_json(payload)
        persona = self._idle(data.persona_id)
        validate_birth({"birth_date": data.dossier.birth_date}, self._today())
        if not data.dossier.name or not data.dossier.city or not data.dossier.occupation:
            raise ValueError("姓名、现居地和身份不能为空")
        written = bool(self._store.all(YearRecord, persona.id))
        if written and persona.dossier is not None and data.dossier.birth_date != persona.dossier.birth_date:
            raise ValueError("履历已经按原来的生日写好，不能再改生日；需要的话请新建一个角色")
        kept = persona.dossier.facts if persona.dossier is not None else []
        persona.dossier = data.dossier
        persona.dossier.facts = [fact for fact in data.facts if fact] if data.facts is not None else kept
        persona.dossier_approved = persona.dossier_approved or data.approve
        self._store.put(persona)
        return {"ok": True}

    def start_build(self, payload: str) -> Dict[str, Any]:
        persona = self._idle(PersonaRef.model_validate_json(payload).persona_id)
        if not persona.dossier_approved:
            raise ValueError("请先确认角色档案")
        return self._jobs.start(persona.id, "build", "撰写履历", lambda progress: self._builder.build(persona.id, progress))

    def job(self, persona_id: str) -> Dict[str, Any]:
        return {"job": self._jobs.status(persona_id)}

    async def cancel_job(self, payload: str) -> Dict[str, Any]:
        await self._jobs.cancel(PersonaRef.model_validate_json(payload).persona_id)
        return {"ok": True}

    # ------------------------------------------------ 年表与朋友

    def timeline(self, persona_id: str) -> Dict[str, Any]:
        outline = self._builder.outline(persona_id)
        return {
            "chapters": [item.model_dump() for item in outline.chapters] if outline else [],
            "threads": outline.threads if outline else [],
            "years": [{**item.model_dump(mode="json"), "label": item.label()}
                      for item in self._store.all(YearRecord, persona_id)],
            "months": [item.model_dump(mode="json") for item in self._store.all(PeriodRecord, persona_id)
                       if item.level == "month" and not item.folded],
        }

    def save_year(self, payload: str) -> Dict[str, Any]:
        data = YearSave.model_validate_json(payload)
        self._idle(data.persona_id)
        record = self._store.need(YearRecord, data.id)
        for name in ("title", "place", "summary", "moments", "open_threads"):
            setattr(record, name, getattr(data, name))
        self._store.put(record)
        return {"ok": True}

    def rewrite_year(self, payload: str) -> Dict[str, Any]:
        data = YearRewrite.model_validate_json(payload)
        self._idle(data.persona_id)
        record = self._store.need(YearRecord, data.id)
        if record.source == "lived":
            raise ValueError("这一年是它自己过出来的，只能手动修改，不能重写")

        async def body(progress: Progress) -> None:
            progress.report(f"重写 {record.label()} 年", 0, 1)
            await self._builder.write_year(data.persona_id, (record.start_year, record.end_year), record, data.wish)
            progress.report("重写好了", 1, 1)

        return self._jobs.start(data.persona_id, "year", f"重写 {record.label()} 年", body)

    def friends(self, persona_id: str) -> Dict[str, Any]:
        return {"friends": [item.model_dump(mode="json") for item in self._store.all(Friend, persona_id)]}

    def save_friend(self, payload: str) -> Dict[str, Any]:
        data = FriendSave.model_validate_json(payload)
        self._idle(data.persona_id)
        existing = self._store.need(Friend, data.friend.id)
        friend = data.friend
        friend.persona_id, friend.recent, friend.last_contact = data.persona_id, existing.recent, existing.last_contact
        self._store.put(friend)
        return {"ok": True}

    def remove_friend(self, payload: str) -> Dict[str, Any]:
        data = RecordRef.model_validate_json(payload)
        self._idle(data.persona_id)
        friend = self._store.need(Friend, data.id)
        with self._store.transaction():
            self._store.delete(friend)
            for plan in self._plans.live(data.persona_id):
                if friend.id in plan.companions:
                    plan.companions.remove(friend.id)
                    self._store.put(plan)
            for block in self._store.all(Block, data.persona_id, since=stamp(self._clock.now())):
                if friend.id in block.company:
                    block.company.remove(friend.id)
                    block.company_mode = block.company_mode if block.company else "none"
                    self._store.put(block)
        return {"ok": True}

    def write_friend(self, payload: str) -> Dict[str, Any]:
        """新认识一位，或按梗概重写已有的一位。"""
        data = FriendInvite.model_validate_json(payload)
        persona = self._idle(data.persona_id)
        if persona.dossier is None or not persona.dossier_approved:
            raise ValueError("请先确认角色档案")
        born = persona.dossier.birth().year
        if not born <= data.sketch.met_year <= self._today().year:
            raise ValueError("相识年份要在角色出生之后、今天之前")
        existing = next((item for item in self._store.all(Friend, data.persona_id) if item.name == data.sketch.name), None)

        async def body(progress: Progress) -> None:
            progress.report(f"写下{data.sketch.name}", 0, 1)
            await self._builder.write_friend(data.persona_id, data.sketch, existing)
            progress.report("写好了", 1, 1)

        return self._jobs.start(data.persona_id, "friend", f"写下{data.sketch.name}", body)

    # ------------------------------------------------ 日子

    def today(self, persona_id: str) -> Dict[str, Any]:
        now = self._clock.now()
        day = self._clock.day_of(now)
        persona = self._store.need(Persona, persona_id)
        start, end = self._clock.bounds(day)
        names = {friend.id: friend.name for friend in self._store.all(Friend, persona_id)}
        blocks = self._store.all(Block, persona_id, since=stamp(start), until=stamp(end))
        block = current_block(blocks, now)
        sketch = next((item for item in self._store.all(DaySketch, persona_id, since=day.isoformat()) if item.day == day), None)
        active = self._store.active_persona()
        return {
            "active": active is not None and active.id == persona.id,
            "now": now.isoformat(), "clock": self._clock.show(now), "day": day.isoformat(),
            "theme": sketch.theme if sketch else "", "evening": sketch.evening_reason if sketch else "",
            "current_id": block.id if block else "", "away_city": self._plans.away_city(persona_id, day),
            "blocks": [
                {**item.model_dump(mode="json"), "from": self._clock.show(item.start), "to": self._clock.show(item.end),
                 "with": [names[friend] for friend in item.company if friend in names]}
                for item in blocks
            ],
            "events": [self._event_card(item, now, names)
                       for item in self._store.all(Event, persona_id, since=stamp(start), until=stamp(end))],
            "days": [item.model_dump(mode="json") for item in self._store.all(PeriodRecord, persona_id, last=8)
                     if item.level != "month"][::-1],
        }

    async def replan(self, payload: str) -> Dict[str, Any]:
        ref = PersonaRef.model_validate_json(payload)
        active = self._store.active_persona()
        if active is None or active.id != ref.persona_id:
            raise ValueError("只有启用中的角色才有今天")
        await self._engine.replan(ref.persona_id)
        return {"ok": True}

    def _event_card(self, event: Event, now: datetime, names: Dict[str, str]) -> Dict[str, Any]:
        """页面也不剧透：还没发生的片段只给出个数。"""
        revealed = event.revealed(now)
        photos: List[Dict[str, Any]] = []
        for episode in revealed:
            for photo_id in episode.photo_ids:
                photo = self._store.get(Photo, photo_id)
                if photo is not None:
                    photos.append({"id": photo.id, "caption": photo.caption, "status": photo.status, "error": photo.error})
        return {
            "id": event.id, "block_id": event.block_id, "day": event.day.isoformat(), "from": self._clock.show(event.start),
            "to": self._clock.show(event.end), "title": event.called(), "opening": event.opening, "place": event.place,
            "status": event.status, "outline": event.outline if event.is_over() else "", "mood": event.mood,
            "with": [names[item.friend_id] for item in event.participants if item.friend_id in names],
            "cast": event.cast.model_dump(), "seed": event.seed.model_dump() if event.is_over() else None,
            "episodes": [{"at": self._clock.show(item.at), "title": item.title, "text": item.text} for item in revealed],
            "coming": len(event.episodes) - len(revealed), "photos": photos, "offered": len(event.offered),
        }

    def events(self, persona_id: str, page: int) -> Dict[str, Any]:
        names = {friend.id: friend.name for friend in self._store.all(Friend, persona_id)}
        found = self._store.all(Event, persona_id)[::-1]
        start = max(0, page) * EVENTS_PER_PAGE
        now = self._clock.now()
        return {"events": [self._event_card(item, now, names) for item in found[start:start + EVENTS_PER_PAGE]],
                "page": max(0, page), "pages": max(1, -(-len(found) // EVENTS_PER_PAGE)), "total": len(found)}

    def photo(self, photo_id: str) -> Dict[str, Any]:
        photo = self._store.need(Photo, photo_id)
        if photo.status != "ready" or photo.taken_at > self._clock.now():
            raise ValueError("这张照片还没有洗好")
        return {"id": photo.id, "data": self._photos.thumb_data_url(photo)}

    def retry_photo(self, payload: str) -> Dict[str, Any]:
        data = RecordRef.model_validate_json(payload)
        photo = self._store.need(Photo, data.id)
        if photo.status != "failed":
            raise ValueError("只有失败的照片才能重洗")
        photo.taken_at = max(photo.taken_at, self._clock.now())
        photo.status, photo.error = "waiting", ""
        self._store.put(photo)
        return {"ok": True}

    # ------------------------------------------------ 计划

    def plans(self, persona_id: str) -> Dict[str, Any]:
        names = {friend.id: friend.name for friend in self._store.all(Friend, persona_id)}
        return {"friends": names, "today": self._today().isoformat(), "plans": [
            {**item.model_dump(mode="json"), "with": [names[friend] for friend in item.companions if friend in names]}
            for item in self._store.all(LongPlan, persona_id)[::-1]]}

    def save_plan(self, payload: str) -> Dict[str, Any]:
        data = PlanSave.model_validate_json(payload)
        self._store.need(Persona, data.persona_id)
        return {"id": self._plans.add(data.persona_id, data.draft, self._clock.day_of(self._clock.now()), "user").id}

    def cancel_plan(self, payload: str) -> Dict[str, Any]:
        data = RecordRef.model_validate_json(payload)
        plan: Optional[LongPlan] = self._store.need(LongPlan, data.id)
        if plan is None or plan.status not in ("confirmed", "ongoing"):
            raise ValueError("这个计划已经结束了")
        plan.status, plan.note = "cancelled", "在页面上取消"
        self._store.put(plan)
        return {"ok": True}

    # ------------------------------------------------ 你们

    async def bonds(self, persona_id: str) -> Dict[str, Any]:
        self._store.need(Persona, persona_id)
        titles = {item["session_id"]: item.get("group_name") or item.get("user_cardname") or item.get("user_nickname") or item["session_id"]
                  for item in await self._streams.refresh()}
        welcome = self._bonds.welcome(persona_id)
        dates = self._store.all(Appointment, persona_id)[::-1]
        return {"bonds": [
            {**bond.model_dump(mode="json", exclude={"reached"}), "title": titles.get(bond.stream_id, bond.stream_id), "pace": bond.pace(),
             "dates": [{"id": item.id, "text": self._appointments.describe(item), "status": item.status, "by": item.proposed_by}
                       for item in dates if item.stream_id == bond.stream_id][:12]}
            for bond in welcome]}

    def _bond(self, ref: RecordRef) -> Bond:
        bond = self._store.need(Bond, ref.id)
        if bond.persona_id != ref.persona_id:
            raise LookupError("这段关系属于另一个角色")
        return bond

    def save_bond(self, payload: str) -> Dict[str, Any]:
        data = BondSave.model_validate_json(payload)
        bond = self._bond(data)
        for name in ("name", "relation", "notes", "boundaries", "tempo", "meeting"):
            setattr(bond, name, getattr(data, name))
        self._store.put(bond)
        return {"ok": True}

    def observe(self, payload: str) -> Dict[str, Any]:
        data = RecordRef.model_validate_json(payload)
        persona = self._idle(data.persona_id)
        bond = self._bond(data)

        async def body(progress: Progress) -> None:
            progress.report("重读你们最近的聊天", 0, 1)
            if not await self._bonds.observe(persona, bond, self._clock.now()):
                raise ValueError("最近一个月聊得还太少，看不出什么")
            progress.report("看明白了", 1, 1)

        return self._jobs.start(persona.id, "observe", "了解你们怎么相处", body)

    def cancel_date(self, payload: str) -> Dict[str, Any]:
        data = RecordRef.model_validate_json(payload)
        item = self._store.need(Appointment, data.id)
        if item.persona_id != data.persona_id or item.status not in ("proposed", "agreed"):
            raise ValueError("这个约已经不作数了")
        self._appointments.decline(item)
        return {"ok": True}
