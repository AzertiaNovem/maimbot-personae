"""拼装一套可以拨着时钟往前走的生活。"""

from random import Random
from typing import Any, Dict

import re

from personae_plugin.personae.chat.absence import Absence
from personae_plugin.personae.chat.bonds import Bonds
from personae_plugin.personae.chat.injection import Injection
from personae_plugin.personae.chat.outreach import Outreach
from personae_plugin.personae.chat.streams import Streams
from personae_plugin.personae.life.appointments import Appointments
from personae_plugin.personae.life.engine import LifeEngine
from personae_plugin.personae.life.plans import Plans
from personae_plugin.personae.life.retention import Retention
from personae_plugin.personae.photos import PhotoStudio
from personae_plugin.personae.recall import Recall

from conftest import FakeHost, FakeModels

BONES = ["同行的人把伞落在末班车上", "天台上有人在给塑料花浇水", "电梯停在一层没有按钮的楼"]


def sketch(blocks, evening="stay_in", **extra) -> Dict[str, Any]:
    return {"theme": "平常", "blocks": blocks, "evening": {"choice": evening, "reason": "想"}, **extra}


def block(start: str, end: str, title: str, kind: str = "leisure", **extra) -> Dict[str, Any]:
    return {"start": start, "end": end, "title": title, "kind": kind, "intention": f"打算{title}", **extra}


DAY = [
    block("05:30", "07:30", "睡觉", "sleep"),
    block("07:30", "12:00", "上课", "duty", place_kind="学校", commitment=2, attention="glance"),
    block("12:00", "13:00", "午饭", "meal", place_kind="餐饮店"),
    block("13:00", "19:00", "画图", "duty", place_kind="学校"),
    block("19:00", "22:00", "看展", "social", place_kind="文娱场所", company=["friend_near"], company_mode="in_person",
          commitment=2, attention="away"),
    block("22:00", "00:30", "闲着", "rest"),
    block("00:30", "05:30", "睡觉", "sleep"),
]


def settled(story_titles=(), reach=None):
    """照原计划落实；标题在 story_titles 里的那段会有故事，在 reach 里的那段会想起聊天里的人。"""

    def answer(_system: str, user: str) -> Dict[str, Any]:
        title, kind = re.search(r"原本的安排：\S+ (.+?)（(\w+)，", user).groups()
        company = ["friend_near"] if "同伴：周渡" in user else []
        return {"title": title, "now_line": f"正在{title}，手边有杯凉掉的茶", "place": "某处", "place_kind": "文娱场所",
                "company": company, "company_mode": "in_person" if company else "none",
                "attention": "away" if kind == "social" else "glance" if title == "上课" else "free",
                "story": title in story_titles, "reach_out": (reach or {}).get(title)}

    return answer


def seed(_system: str, _user: str) -> Dict[str, Any]:
    return {"headline": "末班车与塑料花", "happening": "一把伞留在车上，又在别处出现。" * 5, "twist": "电梯停错了楼",
            "bones": BONES}


def woven(**changes):
    def answer(_system: str, _user: str) -> Dict[str, Any]:
        story = {
            "title": "天台的塑料花", "opening": "展厅门口排着队，周渡在数前面有几个人。",
            "episodes": [
                {"at": "19:30", "title": "伞", "text": "周渡一拍脑袋：同行的人把伞落在末班车上，那把伞还是我的。", "urge": 1},
                {"at": "20:30", "title": "浇水", "text": "推开消防门，天台上有人在给塑料花浇水，浇得很认真，还哼着歌。", "urge": 3,
                 "photo": {"kind": "scene", "caption": "它们今天也很精神", "prompt": "夜里的天台，一排塑料花，浇水的背影"}},
                {"at": "21:30", "title": "电梯", "text": "回去时电梯停在一层没有按钮的楼，门开了又关上，谁都没有说话。", "urge": 1},
            ],
            "outline": "看展的晚上丢了伞，撞见给塑料花浇水的人，又被电梯带到了一层不存在的楼，两个人谁也没敢先开口。",
            "bones": [{"index": index, "quote": bone} for index, bone in enumerate(BONES, 1)],
            "participants": [{"friend_id": "friend_near", "presence": "in_person"}], "mood": "发毛又想笑", "tell_worth": 3,
            "closeness": [{"friend_id": "friend_near", "delta": 3, "why": "一起迷路"}],
        }
        story.update(changes)
        return story

    return answer


def digest(_system: str, _user: str) -> Dict[str, Any]:
    return {"title": "一天", "summary": "上午上课，下午在学校画图，晚上和周渡去看展，路上丢了一把伞。", "highlights": ["塑料花"],
            "moments": [{"when": "十二月", "did": "看展"}]}


def speak(_system: str, user: str) -> Dict[str, Any]:
    """总是想开口，说的就是冒出来的那个念头。"""
    return {"reach": True, "kind": "chat", "message": user.split("冒出的念头")[1].split("：", 1)[1].splitlines()[0], "reason": "想说"}


def observed(_system: str, _user: str) -> Dict[str, Any]:
    return {"name": "阿明", "relation": "常聊天的网友", "pattern": "对方常在晚上先开口，爱开玩笑，接话很快。", "tempo": "偶尔", "enjoys": ["一起看电影"]}


def invite(**changes):
    def answer(_system: str, _user: str) -> Dict[str, Any]:
        date = {"activity": "同时看《千与千寻》", "day": "2026-12-28", "start": "20:00", "end": "22:00", "meeting": "online", **changes}
        return {"reach": True, "kind": "invite", "message": "晚上一起看部片吧", "invitation": date}

    return answer


class Life:
    def __init__(self, store, clock, hand, config) -> None:
        self.host = FakeHost()
        self.models = FakeModels()
        self.models.answers = {
            "SketchDraft": lambda _s, _u: sketch(DAY, "with_friend"), "Settlement": settled(), "EventSeed": seed,
            "Weave": woven(), "DayDigest": digest, "GapDigest": digest, "MonthDigest": digest, "YearDigest": self.year,
            "Decision": speak, "Observation": observed,
        }
        self.store, self.hand, self.clock, self.config = store, hand, clock, config
        self.plans = Plans(store)
        config.photos.provider = "art_journal"
        streams = Streams(self.host, lambda: config)
        self.absence = Absence(self.host, streams, lambda: config, Random(3))
        self.streams = streams
        self.bonds = Bonds(self.host, store, self.models, streams, lambda: config)
        self.appointments = Appointments(store, clock)
        self.outreach = Outreach(self.host, store, clock, self.absence, self.bonds, self.appointments, self.models, lambda: config)
        self.photos = PhotoStudio(self.host, store, store_folder(store), lambda: config.photos)
        self.recall = Recall(store)
        self.injection = Injection(store, clock, self.recall)
        self.retention = Retention(store, clock, Random(1))
        self.engine = LifeEngine(store, self.models, clock, self.plans, self.photos, self.absence, self.bonds, self.outreach,
                                 lambda: config, Random(5))

    @staticmethod
    def year(_system: str, _user: str) -> Dict[str, Any]:
        return {"title": "塑料花之年", "summary": "忙着做课程设计，年底撞见给塑料花浇水的人。" * 3,
                "moments": [{"when": "三月", "did": "通宵画图"}, {"when": "十二月", "did": "看展"}]}

    async def at(self, text: str) -> None:
        """拨到某一刻，并让该发生的都发生。"""
        self.hand.set(text)
        await self.step()

    async def step(self) -> None:
        await self.engine.tick()
        await self.engine.drain()
        await self.engine.tick()
        await self.engine.drain()

    async def run_until(self, text: str, minutes: int = 10) -> None:
        from datetime import datetime

        goal = datetime.fromisoformat(text).replace(tzinfo=self.hand.now.tzinfo)
        while self.hand.now < goal:
            await self.step()
            self.hand.forward(minutes=minutes)
        await self.step()


def store_folder(store):
    from pathlib import Path

    return Path(store._db.execute("PRAGMA database_list").fetchone()[2]).parent / "photos"
