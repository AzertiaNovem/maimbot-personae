"""从一份访谈开始，写完履历，再不停歇地过上半个月，跨过一次旅行和一个新年。"""

from datetime import date, datetime

from personae_plugin.personae.genesis.builder import Builder
from personae_plugin.personae.genesis.interview import CORE_QUESTIONS, compose_dossier
from personae_plugin.personae.jobs import Progress
from personae_plugin.personae.llm import HostModels
from personae_plugin.personae.models import (
    Block, Event, Friend, LongPlan, PeriodRecord, Persona, Photo, YearRecord, stamp,
)

from actor import Actor, ActorHost
from life_kit import Life

ANSWERS = {**{str(item["id"]): "" for item in CORE_QUESTIONS}, "name": "林见夏", "birth_date": "2004-05-17", "places": "泉州，后来杭州",
           "occupation": "大三", "temperament": "慢热", "friend_count": "4"}


async def test_from_interview_to_a_fortnight_of_life(store, clock, hand, config):
    hand.set("2026-12-22T15:20")
    host = ActorHost(Actor())
    models = HostModels(host, lambda step: step)
    dossier = await compose_dossier(models, ANSWERS, [], "", clock.now().date())
    persona = store.put(Persona(label="林见夏", created_at=clock.now(), dossier=dossier, dossier_approved=True))
    await Builder(store, models, lambda: clock.now().date()).build(persona.id, Progress(store, persona.id, "build", "写"))
    assert len(store.all(YearRecord, persona.id)) == 23 and len(store.all(Friend, persona.id)) == 4
    store.activate(persona.id)

    life = Life(store, clock, hand, config)
    life.engine._models = models
    for part in (life.engine._planner, life.engine._weaver, life.engine._compactor, life.bonds, life.outreach):
        part._models = models
    config.sharing.stream_ids = ["private-1"]
    await life.run_until("2027-01-06T06:00", minutes=10)
    assert store.fact("", "life_error") is None

    # 每一天都被完整地过掉：首尾相接，没有重叠，也没有空白。
    blocks = store.all(Block, persona.id, until=stamp(datetime(2027, 1, 6, 5, 30, tzinfo=hand.now.tzinfo)))
    assert blocks[0].start.hour == 15, "从启用的那一刻开始，不补写当天上午"
    for before, after in zip(blocks, blocks[1:], strict=False):
        assert before.end == after.start, (before.title, after.title)
    assert {item.status for item in blocks} == {"done"}

    friends = {item.id: item for item in store.all(Friend, persona.id)}
    trip = next(item for item in store.all(LongPlan, persona.id) if item.city == "成都")
    assert trip.status == "done"
    in_person = [(item.day, friends[friend]) for item in blocks if item.company_mode == "in_person" for friend in item.company]
    for day, friend in in_person:
        if friend.needs_travel:
            assert trip.start_date <= day <= trip.end_date and friend.city == "成都"
        else:
            assert not trip.start_date <= day <= trip.end_date, f"人在成都时不可能在杭州见{friend.name}"
    assert any(friend.name == "苏苓" for _day, friend in in_person), "到了成都就该见到苏苓"

    last_day = next(prompt for prompt in host.prompts if "把一天的流水" in prompt and "12 月 30 日" in prompt.split("流水：")[-2])
    assert "在成都。" in last_day, "旅行最后一天的日记也要写成在外地"

    events = store.all(Event, persona.id)
    assert len(events) >= 8 and all(item.status == "happened" for item in events)
    assert max(sum(item.day == day for item in events) for day in {item.day for item in events}) <= 3
    assert {photo.status for photo in store.all(Photo, persona.id)} == {"ready"}

    # 归档：十二月并成一个月，2026 年并进访谈写下的那一年。
    periods = store.all(PeriodRecord, persona.id)
    assert [item.start for item in periods if item.level == "month"] == [date(2026, 12, 1)]
    assert [item.start for item in periods if item.level == "day" and not item.folded] == [date(2027, 1, day) for day in range(1, 6)]
    years = store.all(YearRecord, persona.id)
    assert len(years) == 23 and years[-1].source == "lived" and years[-1].age_label == "22 岁"

    assert life.host.triggers and all(item["stream_id"] == "private-1" for item in life.host.triggers)
    assert not life.recall.search(persona, clock.now(), "南极 企鹅")

    # 解牌人自始至终没有见过履历和朋友。
    readings = [prompt for prompt in host.prompts if "你是替人解牌的" in prompt]
    assert len(readings) == len(events)
    for prompt in readings:
        assert not any(friend.name in prompt for friend in friends.values())
        assert "五金店" not in prompt and "口琴" not in prompt and "泉州" not in prompt
    days = (date(2027, 1, 6) - date(2026, 12, 22)).days
    daily = len([prompt for prompt in host.prompts if any(mark in prompt for mark in (
        "你替一个角色安排", "时间走到了", "你是替人解牌的", "一位素不相识的解牌人", "把一天的流水"))]) / days
    social = len([prompt for prompt in host.prompts if "此刻的心思" in prompt or "相处模式" in prompt]) / days
    print(f"平均每天 {daily:.1f} 次模型调用，另有 {social:.1f} 次用于想要不要找一个人说话")
    assert social < 10
    assert daily < 14
