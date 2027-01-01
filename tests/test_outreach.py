"""主动找人与邀约：叙事给出念头，相处方式决定分寸，约定排进日程，私事只留在那个聊天里。"""

from datetime import date, datetime, timedelta

import pytest

from personae_plugin.personae.life.appointments import DateDraft
from personae_plugin.personae.life.retention import Retention
from personae_plugin.personae.models import Appointment, Block, Event, PeriodRecord, stamp

from life_kit import Life, invite, settled, sketch, woven
from test_chat import Dice

WANT = {"want": 2, "kind": "chat", "thought": "想起上次聊到一半的那首歌"}


@pytest.fixture
def life(store, clock, hand, config, persona) -> Life:
    config.sharing.stream_ids = ["private-1"]
    made = Life(store, clock, hand, config)
    for index in range(8):
        made.host.say("private-1", hand() - timedelta(days=2, minutes=index), f"晚上好 {index}")
    return made


def bond(life, persona, **changes):
    found = life.bonds.ensure(persona.id, "private-1")
    for key, value in changes.items():
        setattr(found, key, value)
    return life.store.put(found)


def reach(life, title, **changes):
    life.models.answers["Settlement"] = settled(reach={title: {**WANT, **changes}})


def intents(life, stream="private-1"):
    return [item["intent"] for item in life.host.triggers if item["stream_id"] == stream]


def blocks(life, persona, day="2026-12-28"):
    start, end = life.clock.bounds(date.fromisoformat(day))
    return life.store.all(Block, persona.id, since=stamp(start), until=stamp(end))


# ------------------------------------------------ 念头与分寸


async def test_a_passing_thought_becomes_a_message(life, persona):
    reach(life, "午饭")
    await life.run_until("2026-12-28T12:20")
    assert len(intents(life)) == 1 and "上次聊到一半的那首歌" in intents(life)[0] and "主动找阿明说话" in intents(life)[0]


async def test_nobody_is_contacted_without_permission(life, persona, config):
    config.sharing.stream_ids = []
    reach(life, "午饭")
    await life.run_until("2026-12-28T23:00")
    assert not life.host.triggers and "reach_out 写 null" in life.models.of("Settlement")[0]["system"]


async def test_the_same_thought_weighs_differently_by_relationship(life, persona):
    bond(life, persona, tempo="很少")
    reach(life, "午饭")
    await life.run_until("2026-12-28T12:30")
    assert not life.models.of("Decision"), "不太熟的人，一般的念头就咽回去了"
    bond(life, persona, tempo="随时")
    life.outreach._thoughts.clear()
    reach(life, "画图", want=1)
    await life.run_until("2026-12-28T13:20")
    assert len(intents(life)) == 1, "亲近的人，只是想到了也会说"


async def test_pace_follows_the_relationship(life, persona):
    async def spoken(tempo):
        bond(life, persona, tempo=tempo, reached=[], unanswered=0)
        before = len(intents(life))
        while life.hand().hour < 19:
            life.outreach.feel(__import__("personae_plugin.personae.chat.outreach", fromlist=["Impulse"]).Impulse(
                "chat", "又想起一件事", 3, life.hand()))
            await life.step()
            life.host.say("private-1", life.hand() + timedelta(minutes=1), "哈哈")
            life.hand.forward(minutes=30)
        return len(intents(life)) - before

    life.models.answers["SketchDraft"] = lambda _s, _u: sketch([{"start": "05:30", "end": "05:30", "title": "待着", "kind": "leisure"}])
    await life.at("2026-12-28T09:00")
    rarely = await spoken("很少")
    await life.at("2026-12-29T09:00")
    often = await spoken("经常")
    assert rarely == 1 and often == 4


async def test_the_model_may_decide_to_keep_it_to_itself(life, persona):
    life.models.answers["Decision"] = lambda _s, _u: {"reach": False, "reason": "刚聊过"}
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T23:10")
    event = life.store.all(Event, persona.id)[0]
    assert event.weighed == ["private-1"] and not event.offered and not life.host.triggers
    assert len(life.models.of("Decision")) == 1, "同一件事不反复纠结"


async def test_no_interruption_while_already_talking(life, persona):
    reach(life, "午饭")
    await life.run_until("2026-12-28T11:55", minutes=5)
    life.host.say("private-1", life.hand() + timedelta(minutes=4), "在吗")
    await life.at("2026-12-28T12:01")
    assert not life.models.of("Decision")
    await life.at("2026-12-28T12:30")
    assert len(intents(life)) == 1, "聊完了念头还在，再说"


async def test_patience_grows_when_nobody_answers(life, persona):
    async def try_at(moment):
        before = len(intents(life))
        life.hand.set(moment)
        await life.step()
        from personae_plugin.personae.chat.outreach import Impulse

        life.outreach.feel(Impulse("chat", "想聊聊", 3, life.hand()))
        life.outreach._look_again.clear()
        await life.step()
        if len(intents(life)) > before:
            life.host.say("private-1", life.hand() + timedelta(minutes=1), "在忙吗", mine=True)
            return True
        return False

    life.models.answers["SketchDraft"] = lambda _s, _u: sketch([{"start": "05:30", "end": "05:30", "title": "待着", "kind": "leisure"}])
    assert await try_at("2026-12-28T10:00")
    assert not await try_at("2026-12-28T20:00")
    assert await try_at("2026-12-29T10:30")
    assert not await try_at("2026-12-31T10:00")
    assert await try_at("2027-01-01T11:00")
    assert not await try_at("2027-01-05T11:00")
    assert await try_at("2027-01-08T12:00")
    assert not await try_at("2027-02-20T12:00"), "三次之后就等对方先开口"
    life.host.say("private-1", life.hand(), "我回来了")
    assert await try_at("2027-02-21T12:00")


async def test_quiet_hours_hold_a_story_until_morning(life, persona, config):
    config.sharing.quiet_start = "21:00"
    calm = [{**item, "urge": 1} for item in woven()("", "")["episodes"]]
    life.models.answers["Weave"] = woven(episodes=calm)
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T23:00")
    assert not life.host.triggers
    await life.run_until("2026-12-29T13:00")
    assert len(intents(life)) == 1 and "昨天的事" in intents(life)[0] and "没有按钮" in intents(life)[0]


async def test_irresistible_moment_is_told_while_it_happens(life, persona, config):
    config.absence.mode = "soft"
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T20:35")
    assert len(intents(life)) == 1
    assert "塑料花" in intents(life)[0] and "send_life_photo" in intents(life)[0] and "没有按钮" not in intents(life)[0]
    await life.run_until("2026-12-28T23:20")
    assert len(intents(life)) == 1


# ------------------------------------------------ 相处方式


async def test_relationship_is_learned_but_what_the_user_wrote_wins(life, persona):
    bond(life, persona, notes="叫我老板", boundaries="上班别找我")
    await life.at("2026-12-28T07:00")
    found = life.bonds.ensure(persona.id, "private-1")
    assert found.seen_relation == "常聊天的网友" and found.notes == "叫我老板" and found.boundaries == "上班别找我"
    reach(life, "午饭")
    await life.run_until("2026-12-28T12:20")
    prompt = life.models.of("Decision")[0]["user"]
    assert "以此为准）：叫我老板" in prompt and "绝不要：上班别找我" in prompt and "爱开玩笑" in prompt and "晚上好" in prompt


async def test_too_little_talk_draws_no_conclusion(life, persona):
    life.host.messages["private-1"] = life.host.messages["private-1"][:3]
    await life.at("2026-12-28T07:00")
    found = life.bonds.ensure(persona.id, "private-1")
    assert not life.models.of("Observation") and found.observed_at is not None and found.pace() == "偶尔"


async def test_relationship_is_reread_every_few_days(life, persona):
    await life.run_until("2026-12-28T20:00", minutes=30)
    assert len(life.models.of("Observation")) == 1
    await life.at("2026-12-31T08:00")
    assert len(life.models.of("Observation")) == 2


# ------------------------------------------------ 邀约


async def invited(life, persona, **changes) -> Appointment:
    life.models.answers["Decision"] = invite(**changes)
    life.models.answers["SketchDraft"] = lambda _s, _u: sketch([
        {"start": "05:30", "end": "07:30", "title": "睡觉", "kind": "sleep"},
        {"start": "07:30", "end": "12:00", "title": "上课", "kind": "duty", "commitment": 2, "attention": "glance"},
        {"start": "12:00", "end": "19:00", "title": "午饭", "kind": "meal"},
        {"start": "19:00", "end": "23:30", "title": "闲着", "kind": "leisure"},
        {"start": "23:30", "end": "05:30", "title": "睡觉", "kind": "sleep"}])
    reach(life, "午饭", kind="invite")
    await life.run_until("2026-12-28T12:20")
    return life.store.all(Appointment, persona.id)[0]


async def test_invitation_waits_for_an_answer(life, persona):
    item = await invited(life, persona)
    assert item.status == "proposed" and item.id in intents(life)[0] and "千与千寻" in intents(life)[0]
    assert not any(block.appointment_id for block in blocks(life, persona)), "没答应之前不占日程"
    await life.run_until("2026-12-28T20:10")
    assert life.store.need(Appointment, item.id).status == "expired" and len(intents(life)) == 1


async def test_accepted_date_is_kept_on_time_and_remembered(life, persona):
    item = await invited(life, persona)
    life.appointments.accept(item, life.hand())
    day = blocks(life, persona)
    assert [(life.clock.show(block.start), block.title) for block in day][-4:] == [
        ("19:00", "闲着"), ("20:00", "和人有约"), ("22:00", "闲着"), ("23:30", "睡觉")]
    assert all(before.end == after.start for before, after in zip(day, day[1:], strict=False))
    await life.run_until("2026-12-28T19:50")
    assert len(intents(life)) == 1
    await life.at("2026-12-28T20:00")
    assert "约好的时间到了" in intents(life)[1] and not life.absence.closed
    life.host.say("private-1", life.hand() + timedelta(minutes=3), "来了来了")
    await life.run_until("2026-12-28T22:10")
    assert life.store.need(Appointment, item.id).status == "done"
    assert life.bonds.ensure(persona.id, "private-1").shared == ["2026-12-28 一起同时看《千与千寻》"]


async def test_what_you_do_together_stays_in_that_chat(life, persona):
    item = await invited(life, persona)
    life.appointments.accept(item, life.hand())
    bond(life, persona, seen_pattern="喜欢被叫小名")
    await life.at("2026-12-28T20:05")
    ours, others = life.outreach.note(persona.id, "private-1"), life.outreach.note(persona.id, "group-1")
    assert "千与千寻" in "".join(ours) and "小名" in "".join(ours) and others == []
    context = life.engine.context(persona)
    public = life.injection.planner_note(context, False, others) + life.injection.replyer_note(context, "电影", others)
    assert "和人有约" in public and "千与千寻" not in public
    life.host.say("private-1", life.hand(), "开始吧")
    await life.run_until("2026-12-29T06:00", minutes=20)
    diary = life.models.of("DayDigest")[0]["user"] + "".join(item.summary for item in life.store.all(PeriodRecord, persona.id))
    assert "和人有约" in diary and "千与千寻" not in diary
    for call in life.models.calls:
        if call["shape"] not in ("Decision", "Observation"):
            assert "千与千寻" not in call["user"] and "小名" not in call["user"], call["shape"]


async def test_date_for_another_day_waits_for_that_morning(life, persona):
    item = await invited(life, persona, day="2026-12-29")
    life.appointments.accept(item, life.hand())
    assert not any(block.appointment_id for block in blocks(life, persona))
    await life.run_until("2026-12-29T06:00", minutes=20)
    assert "20:00–22:00 已经和人有约" in life.models.of("SketchDraft")[-1]["user"]
    assert [life.clock.show(block.start) for block in blocks(life, persona, "2026-12-29") if block.appointment_id] == ["20:00"]


async def test_replanning_the_day_does_not_lose_the_date(life, persona):
    item = await invited(life, persona)
    life.appointments.accept(item, life.hand())
    await life.engine.replan(persona.id)
    await life.step()
    await life.step()
    assert [life.clock.show(block.start) for block in blocks(life, persona) if block.appointment_id] == ["20:00"]


async def test_being_stood_up_is_remembered(life, persona):
    item = await invited(life, persona)
    life.appointments.accept(item, life.hand())
    await life.run_until("2026-12-28T22:10")
    assert life.store.need(Appointment, item.id).status == "missed"
    assert "对方没有来" in life.bonds.ensure(persona.id, "private-1").shared[0]


async def test_bot_owns_up_when_it_lets_you_down(life, persona):
    item = await invited(life, persona)
    life.appointments.accept(item, life.hand())
    await life.run_until("2026-12-28T19:10")
    mine = Retention(life.store, life.clock, Dice(0.0)).decide(persona.id, "private-1", 1, 50)
    assert mine.block is None or not mine.block.appointment_id, "不会拿你们自己的约来问你留不留"
    held = Retention(life.store, life.clock, Dice(0.0)).decide(persona.id, "group-1", 1, 50)
    assert held.verdict == "stay" and held.block.appointment_id == item.id
    await life.at("2026-12-28T19:20")
    assert life.store.need(Appointment, item.id).status == "broken" and "去不成了" in intents(life)[-1]


async def test_downtime_during_a_date_is_apologised_for(life, persona):
    item = await invited(life, persona)
    life.appointments.accept(item, life.hand())
    await life.at("2026-12-28T22:40")
    assert life.store.need(Appointment, item.id).status == "missed" and "道个歉" in intents(life)[-1]


async def test_invitations_respect_commitments_and_the_kind_of_relationship(life, persona):
    item = await invited(life, persona)
    now = life.hand()

    def found(**changes):
        draft = {"activity": "看片", "day": date(2026, 12, 28), "start": "20:00", "end": "21:00", **changes}
        return "".join(life.appointments.problems(persona.id, DateDraft(**draft), now))

    assert not found()
    assert "已经过去" in found(start="09:00", end="10:00")
    assert "你在睡觉" in found(start="23:00", end="01:00")
    assert "两周" in found(day=date(2027, 3, 1)) and "时长" in found(start="20:00", end="20:05")
    life.appointments.accept(item, now)
    assert "已经和人有约" in found(start="21:00", end="22:30")

    life.models.calls.clear()
    life.models.answers["Decision"] = invite(meeting="in_story", day="2026-12-30")
    bond(life, persona, reached=[])
    from personae_plugin.personae.chat.outreach import Impulse

    life.outreach.feel(Impulse("invite", "想一起去看海", 3, now))
    await life.step()
    assert life.models.of("Decision") and len(life.store.all(Appointment, persona.id)) == 1, "只在线上来往就不能约见面"
    bond(life, persona, meeting="in_story")
    life.outreach.feel(Impulse("invite", "想一起去看海", 3, now))
    await life.step()
    assert life.store.all(Appointment, persona.id)[-1].meeting == "in_story"


async def test_failed_delivery_leaves_no_phantom_invitation(life, persona):
    async def refuse(**_options):
        return {"success": False, "error": "聊天不存在"}

    life.host.trigger = refuse
    life.models.answers["Decision"] = invite()
    reach(life, "午饭")
    await life.run_until("2026-12-28T12:20")
    assert not life.store.all(Appointment, persona.id) and not life.bonds.ensure(persona.id, "private-1").reached


def test_dates_after_midnight_roll_over(life, hand):
    start, end = life.appointments.span(DateDraft(activity="守岁", day=date(2026, 12, 31), start="23:00", end="00:30"))
    assert end - start == timedelta(minutes=90) and start == datetime(2026, 12, 31, 23, tzinfo=hand().tzinfo)
