"""聊天时带上生活：给规划器一张便条，给回复器补上现状和相关回忆。全部只读内存与本地库。"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence
from uuid import uuid4

from ..life.clock import LifeClock, day_label
from ..life.context import LifeContext
from ..models import Block, Event, Photo
from ..recall import Recall
from ..store import Store

MARKER = "【你自己的生活】"
SOON = timedelta(minutes=15)
_ATTENTION = {"free": "能随时看手机", "glance": "在忙，只能隔一阵瞄一眼手机", "away": "顾不上看手机"}
ITEM_SCHEMA = 1


def current_block(blocks: List[Block], now: datetime) -> Optional[Block]:
    return next((block for block in blocks
                 if block.start <= now < block.end and block.status not in ("cancelled", "missed", "done")), None)


def next_block(blocks: List[Block], now: datetime) -> Optional[Block]:
    return next((block for block in blocks if block.start > now and block.status == "sketched"), None)


class Injection:
    def __init__(self, store: Store, clock: LifeClock, recall: Recall) -> None:
        self._store = store
        self._clock = clock
        self._recall = recall

    def _now_lines(self, context: LifeContext) -> List[str]:
        clock, now = self._clock, context.now
        lines = [f"现在是{day_label(now.date())} {clock.show(now)}，你在{context.here()}。"]
        block = current_block(context.blocks, now)
        if block is not None:
            company = context.names(block.company)
            with_whom = f"，{'和' if block.company_mode == 'in_person' else '在线上和'}{company}一起" if company else ""
            lines.append(f"此刻：{block.title}{with_whom}（到 {clock.show(block.end)}）。{block.now_line} {_ATTENTION[block.attention]}。")
        coming = next_block(context.blocks, now)
        if coming is not None:
            company = context.names(coming.company)
            lines.append(f"接下来：{clock.show(coming.start)} 打算{coming.title}{f'，和{company}' if company else ''}。这只是打算，还没发生。")
        return lines

    def _today_lines(self, context: LifeContext, detailed: bool) -> List[str]:
        lines: List[str] = []
        for block in context.blocks:
            if block.status == "cancelled" and block.start <= context.now:
                lines.append(f"{self._clock.show(block.start)} 原本要{block.title}，{block.note}")
            elif block.status == "done" and block.kind not in ("sleep", "rest"):
                lines.append(f"{self._clock.show(block.start)} {block.title}")
        for event in context.events:
            revealed = event.revealed(context.now)
            if not revealed:
                continue
            if detailed:
                lines += [f"{self._clock.show(item.at)}「{event.called()}」{item.text}" for item in revealed]
            else:
                lines.append(f"{self._clock.show(revealed[0].at)}「{event.called()}」{revealed[-1].title}")
        return lines

    def _photo_lines(self, events: List[Event], now: datetime) -> List[str]:
        return [f"{photo.id}：{photo.caption}" for event in events for episode in event.revealed(now)
                for photo_id in episode.photo_ids
                if (photo := self._store.get(Photo, photo_id)) is not None and photo.status == "ready"]

    def planner_note(self, context: LifeContext, away: bool, together: Sequence[str] = ()) -> str:
        now = context.now
        lines = [MARKER, *self._now_lines(context)]
        if away:
            lines.append("你此刻没有在看手机，看不到这些消息，也不能回复。直接结束这一轮，等忙完再说。"
                         "唯一的例外：对方明显遇到了急事，或者有伤害自己、人身安全方面的危险，"
                         "就当作手机一直在震，调用 ask_to_stay，urgency 填 3，about 填 current。")
            return "\n".join(lines)
        today = self._today_lines(context, detailed=False)
        if today:
            lines.append("今天到现在：" + "；".join(today))
        photos = self._photo_lines(context.events, now)
        if photos:
            lines.append("今天拍的照片（聊到时可用 send_life_photo 发）：" + "；".join(photos))
        if context.plan_lines:
            lines.append("放在心上的计划：" + "；".join(context.plan_lines))
        lines += together
        coming = next_block(context.blocks, now)
        if coming is not None and coming.start - now <= SOON and (coming.attention != "free" or coming.commitment > 0):
            lines.append(f"{self._clock.show(coming.start)} 就要去{coming.title}了。正聊着的话，记得自然地说一声。")
        lines.append(
            "你有自己的日子，不是在等人发消息。可以晚点回、简短地回，也可以不回。"
            "对方舍不得你走、想让你留下来陪他，或者想让你推掉安排时，先调用 ask_to_stay，照它给的结果去做，不要自己答应或拒绝。"
            "聊到你的过去、朋友或经历而手边没有依据时，用 recall_my_life 想一想再说，不要现编。"
            "约定了几天以后的事，用 plan_ahead 记下来。"
            "对方约你一起做点什么、而你也愿意时，用 agree_to_meet 定下时间；它说走不开就照实告诉对方，另约时间。")
        return "\n".join(lines)

    def replyer_note(self, context: LifeContext, query: str, together: Sequence[str] = ()) -> str:
        lines = [MARKER, *self._now_lines(context)]
        today = self._today_lines(context, detailed=True)
        if today:
            lines.append("今天到现在：\n" + "\n".join(f"- {item}" for item in today[-8:]))
        lines += together
        memories = self._recall.search(context.persona, context.now, query, limit=3, rarity=0.8) if query.strip() else []
        if memories:
            lines.append("你想起来的相关往事：\n" + "\n".join(f"- {item.show()[:320]}" for item in memories))
        lines.append("以上是你的真实处境。聊到了才提，不要主动汇报行程，也不要和它矛盾；没写到的经历不要编成确有其事。"
                     "还没发生的打算只能说成打算。")
        return "\n".join(lines)


def append_note(kwargs: Dict[str, Any], note: str) -> Dict[str, Any]:
    """作为最后一条用户侧内容附上。放在末尾，前面的内容不变，供应商的提示词缓存仍然命中。"""
    if kwargs.get("item_schema_version") != ITEM_SCHEMA:
        raise ValueError(f"不认识的 Context Item 版本：{kwargs.get('item_schema_version')}")
    item = {
        "item_type": "UserMessageItem",
        "meta": {"item_id": uuid4().hex, "logical_turn_id": None, "timestamp": datetime.now(timezone.utc).isoformat()},
        "parts": [{"type": "text", "text": note}],
    }
    return {**kwargs, "items": [*kwargs["items"], item]}
