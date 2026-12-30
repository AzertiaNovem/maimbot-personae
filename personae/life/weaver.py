"""织事：把解牌者的异想织进角色真实的生活，但不许把它抹平。

产出的片段各有时刻，引擎到点才让它们发生。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Literal

from pydantic import Field

from ..llm import Models
from ..models import (
    Block, Cast, ClosenessChange, Episode, Event, EventSeed, Loose, Participant, Photo, PlanDraft, new_id,
)
from ..prompts import HOUSE_RULES, JSON_ONLY, bullet
from .clock import LifeClock, day_label
from .context import LifeContext, so_far
from .plans import PLAN_FORMAT, Plans

_PUNCTUATION = str.maketrans("", "", " \t\r\n，。、；：？！“”‘’「」『』（）()…—,.;:?!\"'")


class PhotoDraft(Loose):
    kind: Literal["scene", "selfie", "friend", "object"] = "scene"
    caption: str
    prompt: str = Field(min_length=10)


class EpisodeDraft(Loose):
    at: str
    title: str
    text: str = Field(min_length=20)
    urge: int = Field(default=1, ge=0, le=3)
    photo: PhotoDraft | None = None


class BoneProof(Loose):
    index: int = Field(ge=1, le=3)
    quote: str


class Weave(Loose):
    title: str
    opening: str = Field(min_length=6)
    episodes: List[EpisodeDraft] = Field(min_length=2, max_length=4)
    outline: str = Field(min_length=40)
    bones: List[BoneProof]
    participants: List[Participant] = Field(default_factory=list)
    mood: str = ""
    tell_worth: int = Field(default=1, ge=0, le=3)
    irreversible: bool = False
    closeness: List[ClosenessChange] = Field(default_factory=list)
    new_plans: List[PlanDraft] = Field(default_factory=list, max_length=1)


@dataclass(frozen=True)
class Woven:
    event: Event
    photos: List[Photo]


def flatten(text: str) -> str:
    return text.translate(_PUNCTUATION)


class Weaver:
    def __init__(self, models: Models, clock: LifeClock, plans: Plans) -> None:
        self._models = models
        self._clock = clock
        self._plans = plans

    async def weave(self, context: LifeContext, block: Block, cast: Cast, seed: EventSeed, *,
                    allow_irreversible: bool, max_photos: int) -> Woven:
        clock = self._clock
        # 模型可能要想上一两分钟，片段从现在往后排，不能安排在已经过去的时刻。
        first = min(max(context.now, block.start) + timedelta(minutes=3), block.end).replace(second=0, microsecond=0)
        bones = "\n".join(f"{index}. {bone}" for index, bone in enumerate(seed.bones, 1))
        irreversible = "" if allow_irreversible else "- 不写死亡、重伤、绝交这类无法挽回的事，irreversible 填 false。\n"
        photo_rule = (
            f"- photo：最多 {max_photos} 个片段配照片，其余写 null。prompt 写给画图模型：主体、环境、光线、角度，人物要写出外貌，"
            "不写人名，不写画面外的事。\n  kind：scene 风景场面 / selfie 自拍 / friend 拍朋友 / object 拍东西。"
        ) if max_photos else "- photo：这次不拍照，一律写 null。"
        system = f"""一位素不相识的解牌人给出了一段异想。它将在接下来这段时间里真实发生，请把它织进角色的生活。

- 解牌人的三根骨头必须原样发生。可以给无名的人安上身份、把地点落到实处，但不许改掉、解释掉、说成误会或梦。
  如果它和角色平时的样子不搭，就让角色为此手足无措，而不是换掉骨头。
- 在场的朋友要像他们自己：按资料里的脾气和说话习惯开口。至少一个片段里有人说了一句值得记住的话，或者看见了一个值得拍下来的画面。
- opening：刚开始时的情形，不透露后面。
- episodes：2 到 4 个片段，按时间先后，at 在 {clock.show(first)} 到 {clock.show(block.end)} 之间，互相隔开。片段会到点才发生，
  所以每段只写那一刻，不许提前说破后面的事。text 80 到 160 字。urge 是当场就想告诉别人的程度，0 到 3。
{photo_rule}
- outline：整件事结束后的概述，120 字左右。
- bones：逐根摘出 opening、episodes 或 outline 里体现它的原句片段（quote，6 到 30 字，必须一字不差）。
- participants：到场的朋友。今天见不到面的朋友只能是 online。临时出现的陌生人不用列。
- tell_worth：事后多想讲给别人听，0 到 3。
- closeness：与朋友亲近度的细微变化，-5 到 5，没有就空着。
- new_plans：只有事情里真的约了什么才写，最多一个。
{irreversible}{HOUSE_RULES}
{JSON_ONLY}
格式：{{"title": "", "opening": "", "episodes": [{{"at": "HH:MM", "title": "", "text": "", "urge": 1, "photo": {{"kind": "scene", "caption": "角色自己会怎么配字", "prompt": ""}}}}], "outline": "",
"bones": [{{"index": 1, "quote": ""}}, {{"index": 2, "quote": ""}}, {{"index": 3, "quote": ""}}],
"participants": [{{"friend_id": "", "presence": "in_person"}}], "mood": "", "tell_worth": 1, "irreversible": false,
"closeness": [{{"friend_id": "", "delta": 1, "why": ""}}], "new_plans": [{PLAN_FORMAT}]}}"""
        portraits = bullet(
            f"[{friend.id}] {friend.name}：{friend.getting_along} 说话：{friend.speech} 外貌：{friend.appearance}"
            for friend in context.friends.values() if friend.id in block.company)
        user = f"""现在：{day_label(context.day)} {clock.show(context.now)}，人在{context.here()}。

角色：
{context.character()}

最近几天：
{bullet(context.recent_lines)}
长期计划：
{bullet(context.plan_lines)}

所有朋友：
{context.friends_text()}
这段时间的同伴，细一些：
{portraits}

今天到现在：
{chr(10).join(so_far(context, clock)) or '（刚开始）'}

这段时间：{clock.show(block.start)}–{clock.show(block.end)} {block.title}，{block.place or block.place_kind}，同伴：{context.names(block.company) or '无'}。{block.now_line}

解牌人的异想：
{seed.headline}
{seed.happening}
拐弯：{seed.twist}
说不清的细节：{seed.strange_detail}
余味：{seed.mood}
三根骨头：
{bones}"""

        def check(result: Weave) -> List[str]:
            problems: List[str] = []
            whole = flatten(result.opening + "".join(item.text for item in result.episodes) + result.outline)
            proofs: Dict[int, str] = {proof.index: proof.quote for proof in result.bones}
            for index, bone in enumerate(seed.bones, 1):
                quote = flatten(proofs.get(index, ""))
                if len(quote) < 4:
                    problems.append(f"第 {index} 根骨头没有给出原句：{bone}")
                elif quote not in whole:
                    problems.append(f"第 {index} 根骨头的 quote 在正文里找不到，要一字不差地摘录：{bone}")
            previous = first - timedelta(seconds=1)
            for item in result.episodes:
                try:
                    at = clock.end_at(context.day, item.at)
                except ValueError as error:
                    problems.append(str(error))
                    continue
                if not first <= at <= block.end:
                    problems.append(f"片段「{item.title}」要在 {clock.show(first)} 到 {clock.show(block.end)} 之间")
                if at <= previous:
                    problems.append(f"片段「{item.title}」要晚于前一个")
                previous = at
            for person in result.participants:
                if person.friend_id not in context.friends:
                    problems.append(f"participants 里没有这位朋友：{person.friend_id}")
                elif person.presence == "in_person" and not context.reachable(person.friend_id):
                    problems.append(f"{context.friends[person.friend_id].name} 在外地，不能当面出现，只能 online")
            problems += [f"closeness 里没有这位朋友：{change.friend_id}"
                         for change in result.closeness if change.friend_id not in context.friends]
            if result.irreversible and not allow_irreversible:
                problems.append("出现了无法挽回的事，请改成可以过去的")
            for plan in result.new_plans:
                problems += self._plans.problems(context.persona.id, plan, context.day)
            return problems

        result = await self._models.structured("weaver", system, user, Weave, check=check)
        return self._assemble(context, block, cast, seed, result, max_photos)

    def _assemble(self, context: LifeContext, block: Block, cast: Cast, seed: EventSeed, result: Weave,
                  max_photos: int) -> Woven:
        event = Event(
            id=new_id(Event.KIND), persona_id=context.persona.id, block_id=block.id, day=context.day,
            start=block.start, end=block.end, title=result.title, occasion=block.title, opening=result.opening, outline=result.outline,
            place=block.place or block.place_kind, cast=cast, seed=seed, participants=result.participants,
            mood=result.mood, tell_worth=result.tell_worth,
            closeness=result.closeness, plan_drafts=result.new_plans)
        photos: List[Photo] = []
        for item in result.episodes:
            at: datetime = self._clock.end_at(context.day, item.at)
            episode = Episode(id=new_id("ep"), at=at, title=item.title, text=item.text, urge=item.urge)
            if item.photo is not None and len(photos) < max_photos:
                photo = Photo(id=new_id(Photo.KIND), persona_id=context.persona.id, event_id=event.id,
                              episode_id=episode.id, kind=item.photo.kind, caption=item.photo.caption,
                              prompt=item.photo.prompt, taken_at=at)
                photos.append(photo)
                episode.photo_ids.append(photo.id)
            event.episodes.append(episode)
        return Woven(event, photos)
