"""人间履历 Personae：插件入口。组件声明在这里，行为都在 personae 包内。"""

from datetime import date
from typing import Any, Callable, ClassVar, Dict, List, Optional

import asyncio

from maibot_sdk import API, CONFIG_RELOAD_SCOPE_SELF, HookHandler, MaiBotPlugin, Tool
from maibot_sdk.types import ErrorPolicy, HookMode, HookOrder, ToolParameterInfo, ToolParamType
from pydantic import ValidationError

from .personae.chat.absence import Absence
from .personae.chat.bonds import Bonds
from .personae.chat.injection import MARKER, Injection, append_note
from .personae.chat.outreach import Outreach
from .personae.chat.streams import Streams
from .personae.jobs import Jobs
from .personae.life.appointments import Appointments, DateDraft
from .personae.life.clock import LifeClock
from .personae.life.engine import LifeEngine
from .personae.life.plans import Plans
from .personae.life.retention import EMERGENCY, Retention
from .personae.llm import HostModels, describe
from .personae.models import Appointment, Block, Event, Friend, Persona, Photo, PlanDraft
from .personae.page import PageService
from .personae.photos import PhotoError, PhotoStudio
from .personae.recall import Recall
from .personae.store import Store
from .settings import PersonaeConfig

# 这些插件也会往聊天里注入日程，同时启用时两份生活会互相矛盾。
_RIVALS = {
    "Rabbit-Jia-Er.MaiTrace": "MaiTrace（麦时迹）",
    "maibot-community.mai-life": "麦麦生活",
    "mailife.mai-life": "麦麦生活",
    "xuqian13.autonomous_planning_plugin": "麦麦自主规划插件",
    "Natural-Selectionn.maibot-auto-planning-plugin": "AutoPlanning",
}


def _text(name: str, description: str, required: bool = True) -> ToolParameterInfo:
    return ToolParameterInfo(name=name, param_type=ToolParamType.STRING, description=description, required=required)


def _integer(name: str, description: str, required: bool = False) -> ToolParameterInfo:
    return ToolParameterInfo(name=name, param_type=ToolParamType.INTEGER, description=description, required=required)


def _said(content: str, success: bool = True) -> Dict[str, Any]:
    return {"success": success, "content": content}


class PersonaePlugin(MaiBotPlugin):
    config_model: ClassVar[type[PersonaeConfig]] = PersonaeConfig

    def __init__(self) -> None:
        super().__init__()
        self._store: Optional[Store] = None
        self._rivals: List[str] = []
        self._lifecycle = asyncio.Lock()

    # ------------------------------------------------ 生命周期

    async def on_load(self) -> None:
        async with self._lifecycle:
            await self._start()

    async def on_unload(self) -> None:
        async with self._lifecycle:
            await self._stop()

    async def on_config_update(self, scope: str, config_data: Dict[str, Any], version: str) -> None:
        del config_data, version
        if scope != CONFIG_RELOAD_SCOPE_SELF:
            return
        # 时区、一天的起点等会影响所有部件，整体重建最不容易出错；数据都在库里。
        async with self._lifecycle:
            await self._stop()
            await self._start()

    async def _start(self) -> None:
        if not self.config.plugin.enabled:
            self.ctx.logger.info("人间履历未启用")
            return
        clock = LifeClock(self.config.life.timezone, self.config.life.day_start)
        store = Store(self.ctx.paths.data_dir / "personae.db")

        def settings() -> PersonaeConfig:
            return self.config

        models = HostModels(self.ctx, lambda step: getattr(self.config.models, step))
        self._store = store
        self._clock = clock
        self._plans = Plans(store)
        self._recall = Recall(store)
        self._retention = Retention(store, clock)
        self._streams = Streams(self.ctx, settings)
        self._absence = Absence(self.ctx, self._streams, settings)
        self._photos = PhotoStudio(self.ctx, store, self.ctx.paths.data_dir / "photos", lambda: self.config.photos)
        self._injection = Injection(store, clock, self._recall)
        self._jobs = Jobs(store)
        self._bonds = Bonds(self.ctx, store, models, self._streams, settings)
        self._appointments = Appointments(store, clock)
        self._outreach = Outreach(self.ctx, store, clock, self._absence, self._bonds, self._appointments, models, settings)
        self._engine = LifeEngine(store, models, clock, self._plans, self._photos, self._absence, self._bonds, self._outreach,
                                  settings)
        self._page = PageService(self.ctx, store, models, self._jobs, clock, self._plans, self._engine, self._photos,
                                 self._bonds, self._appointments, self._streams, lambda: self._rivals)
        self._engine.start()

    async def _stop(self) -> None:
        if self._store is None:
            return
        await self._engine.stop()
        await self._jobs.close()
        await self._absence.release()
        self._store.close()
        self._store = None

    # ------------------------------------------------ 聊天 Hook

    def _living(self, session_id: str) -> Optional[Persona]:
        """这个聊天里此刻由哪个角色在生活；没有启用或被排除时为 None。"""
        if self._store is None or not session_id or self._streams.excluded(session_id):
            return None
        return self._store.active_persona()

    @HookHandler("maisaka.planner.before_request", name="personae_planner_note", mode=HookMode.BLOCKING,
                 order=HookOrder.LATE, error_policy=ErrorPolicy.SKIP)
    async def on_planner_request(self, **kwargs: Any) -> Dict[str, Any]:
        session_id = str(kwargs.get("session_id") or "")
        persona = self._living(session_id)
        if persona is None:
            return {"action": "continue"}
        context = self._engine.context(persona)
        away = await self._absence.covers(session_id)
        if away:
            self._absence.note_unread(session_id, context.now)
        if not away and not self.config.chat.inject:
            return {"action": "continue"}
        together = self._outreach.note(persona.id, session_id)
        return {"action": "continue",
                "modified_kwargs": append_note(kwargs, self._injection.planner_note(context, away, together))}

    @HookHandler("maisaka.replyer.before_request", name="personae_replyer_note", mode=HookMode.BLOCKING,
                 order=HookOrder.LATE, error_policy=ErrorPolicy.SKIP)
    async def on_replyer_request(self, **kwargs: Any) -> Dict[str, Any]:
        session_id = str(kwargs.get("session_id") or "")
        persona = self._living(session_id)
        # 其他插件请求的长文写作不是聊天回复，不受影响。
        if persona is None or str(kwargs.get("request_type") or "").startswith("plugin."):
            return {"action": "continue"}
        now = self._clock.now()
        if await self._absence.covers(session_id):
            self._absence.note_unread(session_id, now)
            return {"action": "abort", "custom_result": {"reason": "此刻没有在看手机，不能回复。请结束这一轮，等忙完再说。"}}
        if not self.config.chat.inject:
            return {"action": "continue"}
        query = f"{kwargs.get('match_text') or ''} {kwargs.get('reply_reason') or ''}"
        note = self._injection.replyer_note(self._engine.context(persona, now), query,
                                            self._outreach.note(persona.id, session_id))
        extra = str(kwargs.get("extra_prompt") or "")
        if MARKER in extra:
            return {"action": "continue"}
        return {"action": "continue", "modified_kwargs": {**kwargs, "extra_prompt": f"{extra}\n\n{note}".strip()}}

    # ------------------------------------------------ 工具

    @Tool("recall_my_life",
          description="回想你自己的过去：某一年经历过什么、和某位朋友的往事、最近的见闻。聊到自己的经历而手边没有依据时先用它，"
                      "想不起来就说记不清，不要编。可以只给年份或朋友，不给关键词。",
          parameters=[
              _text("query", "想回忆的内容，写几个具体的词，可以带上近义词，例如“海边 看海 沙滩”", required=False),
              _integer("year", "公历年份，例如 2019"),
              _text("friend", "朋友的名字", required=False),
          ], core_tool=True)
    async def recall_my_life(self, query: str = "", year: Optional[int] = None, friend: str = "",
                             stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None:
            return _said("现在没有可以回想的生活记录", False)
        found = self._recall.search(persona, self._clock.now(), query, year=year, friend=friend, limit=6)
        if not found:
            return _said("想不起来有这回事。不要编造，可以说记不清了，或者说没有过。")
        return _said("你想起来：\n" + "\n".join(f"- {memory.show()}" for memory in found))

    @Tool("my_plans", description="看看自己今天接下来的打算和以后的长期计划，例如被约时间、被问到旅行安排时。",
          parameters=[], core_tool=True)
    async def my_plans(self, stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None:
            return _said("现在没有安排可看", False)
        context = self._engine.context(persona)
        coming = [f"- {self._clock.show(block.start)}–{self._clock.show(block.end)} {block.title}"
                  f"{'（和' + context.names(block.company) + '）' if block.company else ''}"
                  for block in context.blocks if block.end > context.now and block.status in ("sketched", "ongoing")]
        plans = [f"- {line}" for line in context.plan_lines]
        return _said("今天接下来（只是打算，还会变）：\n" + ("\n".join(coming) or "- 没有安排")
                     + "\n以后：\n" + ("\n".join(plans) or "- 没有计划"))

    @Tool("plan_ahead",
          description="把几天以后的事定进自己的日程：旅行、去外地看朋友、考试、庆祝。只在真的决定了才用。出行计划会让你到时候人在外地。",
          parameters=[
              _text("title", "计划的名字"),
              ToolParameterInfo(name="kind", description="类型", enum_values=[
                  "trip", "visit", "exam", "project", "celebration", "other"]),
              _text("start_date", "开始日期 YYYY-MM-DD"),
              _text("end_date", "结束日期 YYYY-MM-DD，当天结束就与开始相同"),
              _text("city", "离开本地时的目的地城市", required=False),
              _text("friends", "同行朋友的名字，用顿号分隔", required=False),
              _text("detail", "具体打算，不要写进聊天对象的私事", required=False),
          ], core_tool=True)
    async def plan_ahead(self, title: str, kind: str, start_date: str, end_date: str, city: str = "", friends: str = "",
                         detail: str = "", stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None or self._store is None:
            return _said("现在不能安排计划", False)
        known = {friend.name: friend.id for friend in self._store.all(Friend, persona.id)}
        names = [name.strip() for name in friends.replace("，", "、").replace(",", "、").split("、") if name.strip()]
        strangers = [name for name in names if name not in known]
        if strangers:
            return _said(f"你的朋友里没有：{'、'.join(strangers)}。聊天对象不要写进同行名单。", False)
        try:
            draft = PlanDraft(title=title, kind=kind, start_date=date.fromisoformat(start_date),
                              end_date=date.fromisoformat(end_date), city=city, detail=detail,
                              companions=[known[name] for name in names])
            plan = self._plans.add(persona.id, draft, self._clock.day_of(self._clock.now()), "chat")
        except ValidationError as error:
            return _said("没有记下来：" + "；".join(describe(error)), False)
        except ValueError as error:
            return _said(f"没有记下来：{error}", False)
        return _said(f"记下了：{plan.title}，{plan.start_date} 至 {plan.end_date}")

    @Tool("agree_to_meet",
          description="对方约你一起做点什么、而你也愿意时，把它定进自己的日程。返回走不开就照实告诉对方，另约时间。"
                      "几天以上的旅行用 plan_ahead。",
          parameters=[
              _text("activity", "一起做什么，例如“同时看《千与千寻》”"),
              _text("day", "日期 YYYY-MM-DD"),
              _text("start_time", "开始 HH:MM"),
              _text("end_time", "结束 HH:MM，说不准就按常理估一个"),
              ToolParameterInfo(name="in_story", param_type=ToolParamType.BOOLEAN, required=False, default=False,
                                description="是否在故事里见面（由你们在聊天里演出来）；隔着屏幕一起做填 false"),
          ], core_tool=True)
    async def agree_to_meet(self, activity: str, day: str, start_time: str, end_time: str, in_story: bool = False,
                            stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None:
            return _said("现在不能约时间", False)
        bond = self._bonds.find(persona.id, stream_id)
        if in_story and bond is not None and bond.meeting == "online":
            return _said("你们只在线上一起做事，不在故事里见面。换个隔着屏幕也能一起做的。", False)
        try:
            draft = DateDraft(activity=activity, day=date.fromisoformat(day), start=start_time, end=end_time,
                              meeting="in_story" if in_story else "online")
            made = self._appointments.add(persona.id, stream_id, draft, self._clock.now(), proposed_by="user")
        except ValidationError as error:
            return _said("没有约成：" + "；".join(describe(error)), False)
        except ValueError as error:
            return _said(f"没有约成：{error}", False)
        return _said(f"约好了：{self._appointments.describe(made)}（编号 {made.id}）。到时候你会准时来。")

    @Tool("answer_invitation",
          description="记下对方对约定的答复：你约了对方，对方答应、拒绝或想改时间；或者说定的约要取消、改期。"
                      "改时间时把新的日期和起止时间写全。",
          parameters=[
              _text("invitation_id", "约定的编号，形如 appointment_xxxxxxxxxxxx"),
              ToolParameterInfo(name="answer", description="accept 答应 / decline 拒绝或取消 / change 改时间",
                                enum_values=["accept", "decline", "change"]),
              _text("day", "改到哪天 YYYY-MM-DD", required=False),
              _text("start_time", "新的开始 HH:MM", required=False),
              _text("end_time", "新的结束 HH:MM", required=False),
          ], core_tool=True)
    async def answer_invitation(self, invitation_id: str, answer: str, day: str = "", start_time: str = "", end_time: str = "",
                                stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None or self._store is None:
            return _said("现在没有约定", False)
        item = self._store.get(Appointment, invitation_id.strip())
        if item is None or item.persona_id != persona.id or item.stream_id != stream_id or item.status not in ("proposed", "agreed"):
            return _said("没有这个还作数的约定", False)
        if answer == "decline":
            self._appointments.decline(item)
            return _said("记下了，这次不约了。大方一点，不要追问或换个说法再约。")
        try:
            moved = None
            if answer == "change":
                moved = DateDraft(activity=item.activity, day=date.fromisoformat(day), start=start_time, end=end_time, meeting=item.meeting)
            self._appointments.accept(item, self._clock.now(), moved)
        except ValidationError as error:
            return _said("没有改成：" + "；".join(describe(error)), False)
        except ValueError as error:
            return _said(f"没有约成：{error}。照实告诉对方，看看换个时间。", False)
        return _said(f"说定了：{self._appointments.describe(item)}。到时候你会准时来。")

    @Tool("ask_to_stay",
          description="对方挽留你、不想让你走、想让你推掉安排或晚点睡来陪他时，用它问问自己到底留不留。"
                      "结果就是你的决定，照着做，不要反悔，也不要因为对方再三央求就改口。",
          parameters=[
              _integer("urgency", "对方有多需要你：0 随口一说，1 有点想，2 很难过或很需要，3 真的有急事或人身安全问题", required=True),
              ToolParameterInfo(name="about", description="对方想让你放下的是哪件事：upcoming 马上要去做的（默认），current 眼下正在做的",
                                enum_values=["upcoming", "current"], required=False, default="upcoming"),
          ], core_tool=True)
    async def ask_to_stay(self, urgency: int = 0, about: str = "upcoming", stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None or self._store is None:
            return _said("现在没有要去的地方", False)
        away = await self._absence.covers(stream_id)
        if away and urgency < EMERGENCY:
            return _said("你此刻没有在看手机，没听见这句话。结束这一轮，等忙完再说。", False)
        result = self._retention.decide(persona.id, stream_id, urgency, self.config.retention.independence,
                                        "current" if about == "current" else "upcoming")
        if result.block is None:
            return _said("你接下来几个小时本来就没有要紧的安排，可以继续聊。")
        block: Block = result.block
        if away:
            # 立刻结束“不在”的状态，这一轮接下来就能回复。
            self._absence.forget_unread(stream_id)
            await self._engine.tick()
            return _said(f"手机一直在震，你放下「{block.title}」去看了。现在可以回复对方，先回应最要紧的那句话。")
        company = "、".join(friend.name for item in block.company
                           if (friend := self._store.get(Friend, item)) is not None)
        again = "" if result.first_time else "这件事你已经决定过了，不再改。"
        if result.verdict == "stay":
            cost = f"你跟{company}约好了，得去说一声不去了，心里有点过意不去。" if company and block.commitment else ""
            late = "你决定晚点再睡。" if block.kind == "sleep" else (
                f"你决定留下来，「{block.title}」{'到此为止' if block.status == 'done' else '不去了'}。")
            return _said(f"{again}{late}{cost}")
        company_reason = f"{company}还在等你。" if company else ""
        going = "还是要继续" if block.start <= self._clock.now() else "还是要去"
        return _said(f"{again}你决定{going}「{block.title}」（{self._clock.show(block.start)}–{self._clock.show(block.end)}）。{company_reason}"
                     "按你的性子告诉对方，可以舍不得，但不要松口。")

    @Tool("send_life_photo",
          description="把你自己生活里拍的照片发到当前聊天。只能发生活便条或 recall 中出现过编号的照片。",
          parameters=[_text("photo_id", "照片编号，形如 photo_xxxxxxxxxxxx")], core_tool=True)
    async def send_life_photo(self, photo_id: str, stream_id: str = "", **kwargs: Any) -> Dict[str, Any]:
        del kwargs
        persona = self._living(stream_id)
        if persona is None or self._store is None:
            return _said("现在没有照片可发", False)
        photo = self._store.get(Photo, photo_id.strip())
        if photo is None or photo.persona_id != persona.id or photo.taken_at > self._clock.now():
            return _said("没有这张照片", False)
        if photo.status != "ready":
            return _said("这张照片还没弄好，先用嘴说说吧", False)
        if await self._absence.covers(stream_id):
            return _said("你此刻没有在看手机，发不了", False)
        try:
            sent = await self.ctx.send.image(self._photos.full_base64(photo), stream_id)
        except PhotoError as error:
            return _said(str(error), False)
        if not sent:
            return _said("照片没有发出去", False)
        event = self._store.get(Event, photo.event_id)
        if event is not None and stream_id not in event.offered:
            event.offered.append(stream_id)
            self._store.put(event)
        return _said(f"照片已经发出：{photo.caption}。画面：{photo.prompt}")

    # ------------------------------------------------ 页面接口

    async def _serve(self, work: Callable[[], Any]) -> Any:
        """用户能自己解决的问题作为结果返回；宿主只会把抛出的异常显示成“请查看插件日志”。"""
        if self._store is None:
            return {"problem": "插件没有启用，请先在设置里打开"}
        try:
            result = work()
            return await result if asyncio.iscoroutine(result) else result
        except ValidationError as error:
            return {"problem": "；".join(describe(error))}
        except (ValueError, LookupError, PhotoError) as error:
            return {"problem": str(error)}

    @API("page_overview", description="页面：总览")
    async def page_overview(self) -> Dict[str, Any]:
        loaded = await self.ctx.component.list_loaded_plugins()
        self._rivals = sorted({name for key, name in _RIVALS.items() if key in (loaded or [])})
        return await self._serve(lambda: self._page.overview())

    @API("page_interview", description="页面：访谈")
    async def page_interview(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.interview(persona_id))

    @API("page_job", description="页面：任务进度")
    async def page_job(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.job(persona_id))

    @API("page_timeline", description="页面：年表")
    async def page_timeline(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.timeline(persona_id))

    @API("page_friends", description="页面：朋友")
    async def page_friends(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.friends(persona_id))

    @API("page_today", description="页面：今天")
    async def page_today(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.today(persona_id))

    @API("page_events", description="页面：见闻")
    async def page_events(self, persona_id: str, page: int = 0) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.events(persona_id, page))

    @API("page_plans", description="页面：计划")
    async def page_plans(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.plans(persona_id))

    @API("page_bonds", description="页面：你们")
    async def page_bonds(self, persona_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.bonds(persona_id))

    @API("page_photo", description="页面：照片缩略图")
    async def page_photo(self, photo_id: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.photo(photo_id))

    @API("page_create", description="页面：新建角色")
    async def page_create(self, label: str = "") -> Dict[str, Any]:
        return await self._serve(lambda: self._page.create(label))

    @API("page_pause", description="页面：暂停生活")
    async def page_pause(self) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.pause())

    @API("page_remove", description="页面：删除角色")
    async def page_remove(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.remove(payload))

    @API("page_activate", description="页面：启用角色")
    async def page_activate(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.activate(payload))

    @API("page_save_interview", description="页面：保存访谈")
    async def page_save_interview(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.save_interview(payload))

    @API("page_follow_ups", description="页面：问下一轮问题")
    async def page_follow_ups(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.start_follow_ups(payload))

    @API("page_dossier", description="页面：整理档案")
    async def page_dossier(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.start_dossier(payload))

    @API("page_save_dossier", description="页面：保存档案")
    async def page_save_dossier(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.save_dossier(payload))

    @API("page_build", description="页面：撰写履历")
    async def page_build(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.start_build(payload))

    @API("page_cancel_job", description="页面：停止任务")
    async def page_cancel_job(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.cancel_job(payload))

    @API("page_save_year", description="页面：保存年度记录")
    async def page_save_year(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.save_year(payload))

    @API("page_rewrite_year", description="页面：重写年度记录")
    async def page_rewrite_year(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.rewrite_year(payload))

    @API("page_save_friend", description="页面：保存朋友")
    async def page_save_friend(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.save_friend(payload))

    @API("page_remove_friend", description="页面：删除朋友")
    async def page_remove_friend(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.remove_friend(payload))

    @API("page_write_friend", description="页面：撰写朋友")
    async def page_write_friend(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.write_friend(payload))

    @API("page_replan", description="页面：重排今天")
    async def page_replan(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.replan(payload))

    @API("page_retry_photo", description="页面：重洗照片")
    async def page_retry_photo(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.retry_photo(payload))

    @API("page_save_plan", description="页面：新增计划")
    async def page_save_plan(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.save_plan(payload))

    @API("page_cancel_plan", description="页面：取消计划")
    async def page_cancel_plan(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.cancel_plan(payload))

    @API("page_save_bond", description="页面：保存相处方式")
    async def page_save_bond(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.save_bond(payload))

    @API("page_observe", description="页面：重新观察相处方式")
    async def page_observe(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.observe(payload))

    @API("page_cancel_date", description="页面：取消约定")
    async def page_cancel_date(self, payload: str) -> Dict[str, Any]:
        return await self._serve(lambda: self._page.cancel_date(payload))


def create_plugin() -> PersonaePlugin:
    return PersonaePlugin()
