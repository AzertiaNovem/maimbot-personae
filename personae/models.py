"""领域模型。能落库的模型继承 ``Record``，由 ``Store`` 按 KIND 存取。"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import ClassVar, Dict, List, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

PlaceKind = Literal["家里", "学校", "工作场所", "街上", "餐饮店", "商店", "文娱场所", "自然户外", "交通工具", "旅途中", "线上"]
BlockKind = Literal["sleep", "meal", "duty", "chore", "leisure", "social", "travel", "rest"]
Attention = Literal["free", "glance", "away"]
Presence = Literal["in_person", "online"]
Channel = Literal["online", "offline", "both"]
Tempo = Literal["很少", "偶尔", "经常", "随时"]
Meeting = Literal["online", "in_story"]
ReachKind = Literal["chat", "care", "share", "invite"]


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


def stamp(moment: datetime) -> str:
    """统一成 UTC 字符串，夏令时前后也能正确排序。"""
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class Loose(BaseModel):
    """模型输出用：忽略多余字段，去掉首尾空白。"""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class Record(Loose):
    KIND: ClassVar[str] = ""

    id: str = ""
    persona_id: str = ""

    def sort_key(self) -> str:
        return self.id


# ---------------------------------------------------------------- 角色


class Dossier(Loose):
    """访谈后双方认可的事实，其余一切都以它为准。"""

    name: str = ""
    gender: str = ""
    birth_date: str = Field(default="", description="YYYY-MM-DD")
    world: str = Field(default="现实当代", description="所处的世界观")
    hometown: str = ""
    city: str = Field(default="", description="现居地")
    occupation: str = ""
    family: str = ""
    nature: str = Field(default="", description="一句话性情，解牌者也会看到")
    temperament: str = ""
    likes: str = ""
    appearance: str = Field(default="", description="外貌，生成照片时使用")
    turning_points: str = ""
    taboos: str = Field(default="", description="绝不触碰的题材")
    tone: str = Field(default="", description="整段人生的基调")
    friend_wishes: str = ""
    friend_count: int = Field(default=5, ge=0, le=12)
    extra: str = ""
    facts: List[str] = Field(default_factory=list, description="访谈里说过的具体事实，一条一件，写履历时逐条落实")

    def birth(self) -> date:
        return date.fromisoformat(self.birth_date)

    def age_on(self, day: date) -> int:
        born = self.birth()
        return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


@dataclass(frozen=True)
class BasicProfile:
    """解牌者唯一能看到的角色资料。履历与朋友没有字段可放，因此传不进来。"""

    name: str
    age: int
    gender: str
    occupation: str
    city: str
    nature: str

    @classmethod
    def of(cls, dossier: Dossier, day: date) -> "BasicProfile":
        return cls(name=dossier.name, age=dossier.age_on(day), gender=dossier.gender,
                   occupation=dossier.occupation, city=dossier.city, nature=dossier.nature)


class FollowUp(Loose):
    """访谈中的一问一答。只追加不删除，因此下标就是它的编号；答案留空表示作者跳过了。"""

    question: str
    answer: str = ""
    round: int = 0


class Persona(Record):
    KIND: ClassVar[str] = "persona"

    label: str = "未命名角色"
    created_at: datetime
    status: Literal["draft", "ready"] = "draft"
    answers: Dict[str, str] = Field(default_factory=dict)
    follow_ups: List[FollowUp] = Field(default_factory=list)
    interview_over: bool = Field(default=False, description="采访者认为已经问够了；作者仍可以继续")
    interview_note: str = Field(default="", description="采访者此刻的想法：还想弄清什么，或为什么够了")
    host_persona: str = Field(default="", description="访谈开始时 MaiBot 当前人设的文字")
    dossier: Optional[Dossier] = None
    dossier_approved: bool = False

    def sort_key(self) -> str:
        return stamp(self.created_at)


# ---------------------------------------------------------------- 过往


class LifeChapter(Loose):
    start_year: int
    end_year: int
    theme: str
    place: str = ""
    key_points: List[str] = Field(default_factory=list)


class FriendSketch(Loose):
    name: str
    met_year: int
    channel: Channel = "both"
    city: str = ""
    needs_travel: bool = False
    sketch: str


class LifeOutline(Record):
    KIND: ClassVar[str] = "outline"

    chapters: List[LifeChapter] = Field(min_length=1)
    threads: List[str] = Field(default_factory=list, description="贯穿多年的线索")
    friends: List[FriendSketch] = Field(default_factory=list)
    roster_ready: bool = Field(default=True, description="朋友名单是否已经定下；阶段写完、名单未写时为 False")


class LifeMoment(Loose):
    when: str = Field(description="月份或季节")
    did: str = Field(description="做了什么")
    underwent: str = Field(default="", description="经历、遭遇了什么")
    people: List[str] = Field(default_factory=list)
    feeling: str = ""
    detail: str = Field(default="", description="一个能记很久的细节")


class YearRecord(Record):
    KIND: ClassVar[str] = "year"

    start_year: int
    end_year: int
    age_label: str = ""
    place: str = ""
    title: str
    summary: str
    moments: List[LifeMoment] = Field(default_factory=list)
    open_threads: List[str] = Field(default_factory=list)
    source: Literal["interview", "lived"] = "interview"

    def sort_key(self) -> str:
        return f"{self.start_year:06d}"

    def label(self) -> str:
        return str(self.start_year) if self.start_year == self.end_year else f"{self.start_year}–{self.end_year}"


class Friend(Record):
    KIND: ClassVar[str] = "friend"

    name: str
    gender: str = ""
    age_note: str = ""
    occupation: str = ""
    personality: str = ""
    met_year: int
    how_met: str = Field(description="相识的详细经过")
    getting_along: str = Field(description="相处模式")
    relation: str = Field(default="朋友", description="关系的一句话定位")
    closeness: int = Field(default=50, ge=0, le=100)
    channel: Channel = "both"
    city: str = ""
    needs_travel: bool = Field(default=False, description="见面是否需要远行")
    appearance: str = ""
    speech: str = Field(default="", description="说话习惯")
    shared_memories: List[str] = Field(default_factory=list)
    recent: List[str] = Field(default_factory=list, description="最近的往来，新的在后")
    last_contact: Optional[date] = None

    def sort_key(self) -> str:
        return f"{100 - self.closeness:03d}{self.name}"


# ---------------------------------------------------------------- 日子


class Block(Record):
    """一天中的一段。清晨只是草稿（sketched），到点才落实（ongoing）。"""

    KIND: ClassVar[str] = "block"

    day: date
    start: datetime
    end: datetime
    kind: BlockKind
    title: str
    intention: str = Field(default="", description="清晨时的打算")
    place: str = ""
    place_kind: PlaceKind = "家里"
    company: List[str] = Field(default_factory=list, description="朋友 id")
    company_mode: Literal["none", "in_person", "online"] = "none"
    commitment: int = Field(default=0, ge=0, le=3)
    attention: Attention = "free"
    status: Literal["sketched", "ongoing", "done", "cancelled", "missed"] = "sketched"
    now_line: str = Field(default="", description="落实后：此刻具体在做什么")
    story: Optional[bool] = Field(default=None, description="None 表示还没到决定的时候")
    story_note: str = ""
    note: str = Field(default="", description="改动、取消的原因")
    fixed: bool = Field(default=False, description="已经定好，到点不再重新拿主意")
    appointment_id: str = Field(default="", description="与聊天里的人有约；内容是私事，不写进这里")

    def sort_key(self) -> str:
        return stamp(self.start)


class DaySketch(Record):
    KIND: ClassVar[str] = "day"

    day: date
    theme: str = ""
    evening_choice: Literal["stay_in", "go_alone", "with_friend", "online_friend"] = "stay_in"
    evening_reason: str = ""
    closed: bool = False

    def sort_key(self) -> str:
        return self.day.isoformat()


class DrawnCard(Loose):
    position: str
    name: str
    reversed: bool
    meaning: str


class Cast(Loose):
    cards: List[DrawnCard]
    omens: List[str]


class EventSeed(Loose):
    """解牌者给出的异想，织事者不得抹平其中的骨头。"""

    headline: str
    happening: str
    twist: str
    strange_detail: str = ""
    mood: str = ""
    bones: List[str] = Field(min_length=3, max_length=3)


class Episode(Loose):
    id: str = ""
    at: datetime
    title: str
    text: str
    urge: int = Field(default=1, ge=0, le=3, description="当场就想告诉别人的程度")
    photo_ids: List[str] = Field(default_factory=list)


class Participant(Loose):
    friend_id: str
    presence: Presence


class ClosenessChange(Loose):
    friend_id: str
    delta: int = Field(ge=-5, le=5)
    why: str = ""


class PlanDraft(Loose):
    """模型或用户提出的计划，日期为 YYYY-MM-DD。"""

    title: str
    kind: str = "other"
    start_date: date
    end_date: date
    city: str = ""
    companions: List[str] = Field(default_factory=list)
    detail: str = ""


class Event(Record):
    """一件事。episodes 到了各自的时刻才算发生，outline 要到结束才知道。"""

    KIND: ClassVar[str] = "event"

    block_id: str
    day: date
    start: datetime
    end: datetime
    title: str = Field(description="整件事的名字，会透露结局，结束前不能露面")
    occasion: str = Field(default="", description="当时原本在做什么，例如“看展”")
    opening: str = Field(default="", description="刚开始时看得见的情形")
    outline: str = ""
    place: str = ""
    cast: Cast
    seed: EventSeed
    episodes: List[Episode] = Field(default_factory=list)
    participants: List[Participant] = Field(default_factory=list)
    mood: str = ""
    tell_worth: int = Field(default=1, ge=0, le=3)
    status: Literal["unfolding", "happened", "cut_short"] = "unfolding"
    closeness: List[ClosenessChange] = Field(default_factory=list, description="事情结束时才生效")
    plan_drafts: List[PlanDraft] = Field(default_factory=list, description="事情结束时才定下")
    offered: List[str] = Field(default_factory=list, description="已向哪些聊天提起")
    weighed: List[str] = Field(default_factory=list, description="想过要不要提、最后没提的聊天")

    def sort_key(self) -> str:
        return stamp(self.start)

    def revealed(self, now: datetime) -> List[Episode]:
        """截至此刻已经发生的片段。"""
        return [episode for episode in self.episodes if episode.at <= now]

    def is_over(self) -> bool:
        return self.status != "unfolding"

    def called(self) -> str:
        """此刻可以怎么称呼这件事。"""
        return self.title if self.status == "happened" else self.occasion or "正在经历的事"


class Photo(Record):
    KIND: ClassVar[str] = "photo"

    event_id: str
    episode_id: str
    kind: Literal["scene", "selfie", "friend", "object"] = "scene"
    caption: str
    prompt: str
    taken_at: datetime
    status: Literal["waiting", "generating", "ready", "failed", "dropped"] = "waiting"
    file: str = ""
    error: str = ""

    def sort_key(self) -> str:
        return stamp(self.taken_at)


class LongPlan(Record):
    KIND: ClassVar[str] = "plan"

    title: str
    kind: Literal["trip", "visit", "exam", "project", "celebration", "other"] = "other"
    start_date: date
    end_date: date
    city: str = Field(default="", description="目的地；不离开本地时留空")
    companions: List[str] = Field(default_factory=list, description="朋友 id")
    detail: str = ""
    status: Literal["confirmed", "ongoing", "done", "cancelled"] = "confirmed"
    source: Literal["planner", "story", "chat", "user"] = "planner"
    note: str = ""

    def sort_key(self) -> str:
        return self.start_date.isoformat()

    def is_away(self) -> bool:
        return self.kind in ("trip", "visit") and bool(self.city)


class PeriodRecord(Record):
    """day → month 两级归档；一年结束后并入 YearRecord。gap 是停机期间的概述。"""

    KIND: ClassVar[str] = "period"

    level: Literal["day", "gap", "month"]
    start: date
    end: date
    title: str = ""
    summary: str
    highlights: List[str] = Field(default_factory=list)
    folded: bool = Field(default=False, description="已并入上一级")

    def sort_key(self) -> str:
        return f"{self.start.isoformat()}:{self.level}"


class StayDecision(Record):
    KIND: ClassVar[str] = "stay"

    block_id: str
    stream_id: str
    verdict: Literal["stay", "go"]
    urgency: int
    odds: float
    at: datetime

    def sort_key(self) -> str:
        return stamp(self.at)


# ---------------------------------------------------------------- 与聊天里的人


class Bond(Record):
    """角色与某个聊天对象的相处。只在那个聊天里用，不进入履历、日记和别的聊天。"""

    KIND: ClassVar[str] = "bond"

    stream_id: str
    # 用户写的，观察不会改动
    name: str = Field(default="", description="怎么称呼对方")
    relation: str = ""
    notes: str = Field(default="", description="平时怎么相处")
    boundaries: str = Field(default="", description="不要做的事")
    tempo: Literal["自动", "很少", "偶尔", "经常", "随时"] = "自动"
    meeting: Meeting = Field(default="online", description="一起做的事只在线上，还是也可以在故事里见面")
    # 从聊天里看出来的
    seen_name: str = ""
    seen_relation: str = ""
    seen_pattern: str = ""
    seen_tempo: Tempo = "偶尔"
    enjoys: List[str] = Field(default_factory=list, description="适合一起做的事")
    observed_at: Optional[datetime] = None
    # 往来
    shared: List[str] = Field(default_factory=list, description="一起经历过的事，新的在后")
    reached: List[datetime] = Field(default_factory=list, description="最近几次主动开口的时刻")
    unanswered: int = Field(default=0, description="连续几次主动开口没有等到回音")

    def sort_key(self) -> str:
        return self.stream_id

    def called(self) -> str:
        return self.name or self.seen_name or "对方"

    def pace(self) -> Tempo:
        return self.seen_tempo if self.tempo == "自动" else self.tempo


class Appointment(Record):
    """与聊天里的人约好一起做的事。"""

    KIND: ClassVar[str] = "appointment"

    stream_id: str
    activity: str
    start: datetime
    end: datetime
    meeting: Meeting = "online"
    proposed_by: Literal["bot", "user"] = "bot"
    status: Literal["proposed", "agreed", "ongoing", "done", "declined", "expired", "missed", "broken"] = "proposed"
    block_id: str = ""

    def sort_key(self) -> str:
        return stamp(self.start)
