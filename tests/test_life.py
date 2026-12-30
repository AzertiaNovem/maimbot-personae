from datetime import date

import pytest

from personae_plugin.personae.llm import ModelError
from personae_plugin.personae.models import (
    Block, DaySketch, Event, Friend, LongPlan, PeriodRecord, PlanDraft, YearRecord,
)

from life_kit import DAY, Life, block, settled, sketch, woven


@pytest.fixture
def life(store, clock, hand, config, persona) -> Life:
    return Life(store, clock, hand, config)


def blocks(life, persona):
    return [item for item in life.store.all(Block, persona.id)]


async def test_morning_is_only_a_sketch(life, persona):
    await life.at("2026-12-28T05:30")
    day = blocks(life, persona)
    assert [item.title for item in day] == ["睡觉", "上课", "午饭", "画图", "看展", "闲着", "睡觉"]
    assert [item.status for item in day] == ["ongoing"] + ["sketched"] * 6
    assert all(item.story is None for item in day[1:]), "有没有故事要到时候才决定"
    assert not life.models.of("Settlement") and not life.models.of("EventSeed")


async def test_each_part_settles_when_its_time_comes(life, persona):
    await life.at("2026-12-28T05:30")
    await life.at("2026-12-28T07:31")
    day = blocks(life, persona)
    assert day[0].status == "done" and day[1].status == "ongoing" and "凉掉的茶" in day[1].now_line
    assert day[2].status == "sketched" and len(life.models.of("Settlement")) == 1
    await life.at("2026-12-28T13:01")
    assert "上课" in life.models.of("Settlement")[-1]["user"].split("今天到现在：")[1]


async def test_story_unfolds_episode_by_episode(life, persona):
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T19:10")
    event = life.store.all(Event, persona.id)[0]
    assert event.status == "unfolding"

    def told(moment: str) -> str:
        life.hand.set(moment)
        context = life.engine.context(persona)
        found = life.recall.search(persona, life.hand(), "塑料花 电梯 伞")
        return (life.injection.replyer_note(context, "") + life.injection.planner_note(context, False)
                + "".join(item.text for item in found))

    before = told("2026-12-28T19:10")
    assert "末班车" not in before and "塑料花" not in before
    at_eight = told("2026-12-28T20:00")
    assert "末班车" in at_eight and "塑料花" not in at_eight and "没有按钮" not in at_eight
    later = told("2026-12-28T20:40")
    assert "塑料花" in later and "没有按钮" not in later and "谁也没敢先开口" not in later
    await life.at("2026-12-28T22:01")
    after = told("2026-12-28T22:01")
    assert "没有按钮" in after and "谁也没敢先开口" in after


async def test_closeness_changes_only_once_the_evening_is_over(life, persona):
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T21:00")
    assert life.store.need(Friend, "friend_near").closeness == 60
    await life.at("2026-12-28T22:01")
    friend = life.store.need(Friend, "friend_near")
    assert friend.closeness == 63 and friend.last_contact == date(2026, 12, 28)


async def test_plan_made_during_a_story_counts_only_afterwards(life, persona):
    trip = {"title": "去看苏苓", "kind": "visit", "start_date": "2027-01-10", "end_date": "2027-01-12", "city": "成都"}
    life.models.answers["Settlement"] = settled(["看展"])
    life.models.answers["Weave"] = woven(new_plans=[trip])
    await life.run_until("2026-12-28T21:00")
    assert not life.store.all(LongPlan, persona.id)
    await life.at("2026-12-28T22:01")
    assert life.store.all(LongPlan, persona.id)[0].city == "成都"


async def test_settling_can_shift_the_next_part(life, persona):
    normal = settled()

    def late(system, user):
        return {**normal(system, user), "end": "13:30"} if "上课" in user.split("原本的安排：")[1][:20] else normal(system, user)

    life.models.answers["Settlement"] = late
    life.models.answers["SketchDraft"] = lambda _s, _u: sketch(
        [DAY[0], DAY[1], block("12:00", "14:00", "逛书店"), *[item for item in DAY[3:]]][:3] + [
            block("14:00", "19:00", "画图", "duty"), DAY[4], DAY[5], DAY[6]], "with_friend")
    await life.at("2026-12-28T05:30")
    await life.at("2026-12-28T07:31")
    day = blocks(life, persona)
    assert life.clock.show(day[1].end) == "13:30" == life.clock.show(day[2].start)


async def test_story_limit_is_enforced(life, persona, config):
    config.life.max_stories_per_day = 0
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T19:10")
    assert not life.models.of("EventSeed")
    assert next(item for item in blocks(life, persona) if item.title == "看展").status == "ongoing"


async def test_failed_reading_leaves_an_ordinary_evening(life, persona):
    def broken(_system, _user):
        raise ModelError("解不出来")

    life.models.answers["Settlement"] = settled(["看展"])
    life.models.answers["EventSeed"] = broken
    await life.run_until("2026-12-28T19:10")
    evening = next(item for item in blocks(life, persona) if item.title == "看展")
    assert evening.status == "ongoing" and evening.story is False and "解不出来" in evening.story_note
    assert not life.store.all(Event, persona.id)


async def test_day_becomes_diary_and_next_day_begins(life, persona):
    await life.run_until("2026-12-29T05:40", minutes=20)
    diary = [item for item in life.store.all(PeriodRecord, persona.id) if item.level == "day"]
    assert [item.start for item in diary] == [date(2026, 12, 28)]
    assert [item.closed for item in life.store.all(DaySketch, persona.id)] == [True, False]


async def test_year_turns_into_a_record_like_the_interview_ones(life, persona):
    await life.run_until("2027-01-01T06:00", minutes=30)
    record = life.store.all(YearRecord, persona.id)[-1]
    assert (record.start_year, record.source, record.age_label) == (2026, "lived", "22 岁")
    assert len(life.store.all(YearRecord, persona.id)) == 2, "并入已有的那一年，不另开一份"
    assert "忙着做课程设计" in life.models.of("YearDigest")[0]["user"], "访谈写好的前半年要保留进来"
    assert all(item.folded for item in life.store.all(PeriodRecord, persona.id) if item.start.year == 2026)


async def test_downtime_becomes_one_quiet_summary(life, persona):
    await life.at("2026-12-28T05:30")
    await life.at("2026-12-28T07:31")
    await life.at("2027-01-05T09:00")
    records = life.store.all(PeriodRecord, persona.id)
    gap = [item for item in records if item.level == "gap"]
    assert [(item.start, item.end) for item in gap] == [(date(2026, 12, 29), date(2027, 1, 4))]
    assert not life.store.all(Event, persona.id)
    missed = [item.title for item in blocks(life, persona) if item.status == "missed"]
    assert "看展" in missed, "停机时没过成的安排不能算作发生过"
    assert life.store.need(Friend, "friend_near").last_contact is None


async def test_failed_morning_is_retried_later(life, persona):
    def broken(_system, _user):
        raise ModelError("模型不在")

    good = life.models.answers["SketchDraft"]
    life.models.answers["SketchDraft"] = broken
    await life.at("2026-12-28T05:30")
    assert life.store.fact("", "life_error")["error"] == "模型不在"
    await life.at("2026-12-28T05:35")
    assert len(life.models.of("SketchDraft")) == 1, "十分钟内不反复重试"
    life.models.answers["SketchDraft"] = good
    await life.at("2026-12-28T05:41")
    assert blocks(life, persona) and life.store.fact("", "life_error") is None


async def test_distant_friend_can_be_met_only_on_a_trip(life, persona):
    visit = [DAY[0], block("07:30", "19:00", "赶路", "travel", place_kind="交通工具"),
             block("19:00", "22:00", "吃火锅", "social", place_kind="餐饮店", company=["friend_far"], company_mode="in_person"),
             DAY[5], DAY[6]]
    life.models.answers["SketchDraft"] = lambda _s, _u: sketch(visit, "with_friend")
    await life.at("2026-12-28T05:30")
    assert "苏苓 在外地" in life.store.fact("", "life_error")["error"]
    life.plans.add(persona.id, PlanDraft(title="成都", kind="trip", start_date=date(2026, 12, 28),
                                         end_date=date(2026, 12, 30), city="成都"), date(2026, 12, 28), "user")
    await life.at("2026-12-28T05:41")
    assert any(item.title == "吃火锅" for item in blocks(life, persona))
    assert "人在成都" in life.models.of("SketchDraft")[-1]["user"]


async def test_evening_choice_needs_a_matching_part(life, persona):
    life.models.answers["SketchDraft"] = lambda _s, _u: sketch(DAY, "go_alone")
    await life.at("2026-12-28T05:30")
    assert "evening 选了 go_alone" in life.store.fact("", "life_error")["error"]


def test_overlapping_trips_are_refused(plans, persona):
    first = PlanDraft(title="成都", kind="trip", start_date=date(2027, 1, 1), end_date=date(2027, 1, 5), city="成都")
    plans.add(persona.id, first, date(2026, 12, 28), "user")
    clash = PlanDraft(title="大理", kind="trip", start_date=date(2027, 1, 4), end_date=date(2027, 1, 8), city="大理")
    with pytest.raises(ValueError, match="撞期"):
        plans.add(persona.id, clash, date(2026, 12, 28), "user")
    with pytest.raises(ValueError, match="过去"):
        plans.add(persona.id, clash.model_copy(update={"start_date": date(2020, 1, 1), "end_date": date(2020, 1, 2)}),
                  date(2026, 12, 28), "user")
