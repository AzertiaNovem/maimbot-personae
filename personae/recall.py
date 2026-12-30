"""回忆：按关键词相关度在履历、朋友和日子里查找。

中文按相邻两字切分，用 BM25 排序。几百到几千条记录在内存里即时完成，不需要嵌入模型。
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from math import log
from typing import Dict, List, Optional, Sequence, Set

import re

from .models import Event, Friend, LongPlan, PeriodRecord, Persona, YearRecord
from .store import Store

_WORDS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
# 只剩这些字的词对没有区分度，查询里去掉。
_STOP = set("的了是我你他她它们在有和就都也不吗呢吧啊么这那个一上去说很要会着没好自己")


def terms(text: str) -> List[str]:
    found: List[str] = []
    for word in _WORDS.findall(text.lower()):
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            found += [word[index:index + 2] for index in range(len(word) - 1)]
        else:
            found.append(word)
    return found


@dataclass
class Memory:
    kind: str
    label: str
    text: str
    start_year: int
    end_year: int
    people: Set[str] = field(default_factory=set)
    title: str = ""
    counts: Counter = field(default_factory=Counter)
    size: int = 0

    def __post_init__(self) -> None:
        # 标题与人名重复计入，命中时更靠前。
        words = terms(self.text) + terms(self.title) * 2 + terms(" ".join(self.people)) * 2
        self.counts = Counter(words)
        self.size = len(words)

    def show(self) -> str:
        return f"[{self.label}] {self.title + '：' if self.title else ''}{self.text}"


class Recall:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._key: tuple = ()
        self._memories: List[Memory] = []
        self._spread: Counter = Counter()

    def _refresh(self, persona: Persona, now: datetime) -> None:
        # 未结束的事随时间逐段揭晓，因此索引每分钟至多重建一次。
        key = (persona.id, self._store.revision, int(now.timestamp() // 60))
        if key == self._key:
            return
        self._memories = self._collect(persona, now)
        self._spread = Counter(word for memory in self._memories for word in memory.counts)
        self._key = key

    def _collect(self, persona: Persona, now: datetime) -> List[Memory]:
        store = self._store
        friends = {friend.id: friend for friend in store.all(Friend, persona.id)}
        memories: List[Memory] = []
        for year in store.all(YearRecord, persona.id):
            label = f"{year.label()} 年 {year.age_label}".strip()
            memories.append(Memory("年", label, year.summary, year.start_year, year.end_year, title=year.title))
            for moment in year.moments:
                text = "；".join(part for part in (moment.did, moment.underwent, moment.detail, moment.feeling) if part)
                memories.append(Memory("往事", f"{label} {moment.when}", text, year.start_year, year.end_year,
                                       people=set(moment.people)))
        for friend in friends.values():
            memories.append(Memory("朋友", f"{friend.met_year} 年相识", f"{friend.relation}。{friend.how_met}{friend.getting_along}",
                                   friend.met_year, friend.met_year, {friend.name}, friend.name))
            memories += [Memory("共同经历", f"与{friend.name}", text, friend.met_year, now.year, {friend.name})
                         for text in friend.shared_memories]
            if friend.recent:
                memories.append(Memory("近况", f"与{friend.name}", "；".join(friend.recent), now.year, now.year, {friend.name}))
        for event in store.all(Event, persona.id):
            episodes = event.revealed(now)
            if not episodes and not event.is_over():
                continue
            text = event.outline + "".join(episode.text for episode in episodes) if event.is_over() else \
                "".join(episode.text for episode in episodes)
            memories.append(Memory(
                "见闻", event.day.isoformat(), text, event.day.year, event.day.year,
                {friends[item.friend_id].name for item in event.participants if item.friend_id in friends}, event.called()))
        for period in store.all(PeriodRecord, persona.id):
            memories.append(Memory("日记" if period.level != "month" else "月记", period.start.isoformat(),
                                   period.summary + "；".join(period.highlights), period.start.year, period.end.year,
                                   title=period.title))
        for plan in store.all(LongPlan, persona.id):
            if plan.status != "cancelled":
                memories.append(Memory("计划", f"{plan.start_date} 至 {plan.end_date}", f"{plan.city} {plan.detail}",
                                       plan.start_date.year, plan.end_date.year,
                                       {friends[item].name for item in plan.companions if item in friends}, plan.title))
        return memories

    def search(self, persona: Persona, now: datetime, query: str, *, year: Optional[int] = None, friend: str = "",
               limit: int = 5, kinds: Sequence[str] = (), rarity: float = 0.0) -> List[Memory]:
        """query 可为空，此时只按年份或朋友筛选，保持时间顺序。

        rarity 用于自动联想：命中的词至少要有多独特，1 约等于全部记忆里只出现过一次的词。
        """
        self._refresh(persona, now)
        pool = [memory for memory in self._memories
                if (year is None or memory.start_year <= year <= memory.end_year)
                and (not friend or friend in memory.people or friend in memory.title)
                and (not kinds or memory.kind in kinds)]
        words = [word for word in terms(query) if not set(word) <= _STOP]
        if not words:
            return pool[:limit] if year is not None or friend else []
        average = sum(memory.size for memory in self._memories) / max(1, len(self._memories))
        scored = [(self._score(memory, words, average), index) for index, memory in enumerate(pool)]
        floor = rarity * log(1 + (len(self._memories) - 0.5) / 1.5)
        ranked = sorted((item for item in scored if item[0] > floor), key=lambda item: (-item[0], item[1]))
        return [pool[index] for _score, index in ranked[:limit]]

    def _score(self, memory: Memory, words: List[str], average: float) -> float:
        total = 0.0
        count = len(self._memories)
        weights: Dict[str, float] = {}
        for word in set(words):
            frequency = memory.counts.get(word, 0)
            if not frequency:
                continue
            spread = self._spread[word]
            weights[word] = log(1 + (count - spread + 0.5) / (spread + 0.5))
            total += weights[word] * frequency * 2.2 / (frequency + 1.2 * (0.25 + 0.75 * memory.size / max(1.0, average)))
        return total
