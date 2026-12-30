from datetime import date, timedelta
from random import Random

import pytest

from personae_plugin.personae.chat.injection import append_note
from personae_plugin.personae.life.retention import Retention, odds
from personae_plugin.personae.models import Block, Event, Friend, Photo, StayDecision

from life_kit import Life, settled, woven


class Dice(Random):
    def __init__(self, value: float) -> None:
        super().__init__()
        self.value = value

    def random(self) -> float:
        return self.value


@pytest.fixture
def life(store, clock, hand, config, persona) -> Life:
    return Life(store, clock, hand, config)


async def current(life, persona):
    return next(item for item in life.store.all(Block, persona.id) if item.start <= life.hand() < item.end)


# ------------------------------------------------ 挽留


def test_odds_follow_commitment_urgency_and_independence():
    assert odds(0, 0, 0, 50) > odds(1, 0, 0, 50) > odds(2, 0, 0, 50) > odds(3, 0, 0, 50)
    assert odds(2, 2, 0, 50) > odds(2, 0, 0, 50) > odds(2, 0, 3, 50)
    assert odds(1, 0, 0, 0) > odds(1, 0, 0, 100)
    assert odds(3, 3, 3, 100) == 1.0, "真出事时不掷骰"


async def test_staying_cancels_the_evening_and_the_friend_remembers(life, persona):
    await life.run_until("2026-12-28T18:30")
    life.retention = Retention(life.store, life.clock, Dice(0.0))
    result = life.retention.decide(persona.id, "private-1", 1, 50)
    assert result.verdict == "stay" and result.block.title == "看展"
    await life.at("2026-12-28T19:30")
    now = await current(life, persona)
    evening = [item for item in life.store.all(Block, persona.id) if item.title in ("看展", "留下来陪人聊天")]
    assert {item.title: item.status for item in evening} == {"看展": "cancelled", "留下来陪人聊天": "ongoing"}
    assert now is not None and not life.absence.closed
    friend = life.store.need(Friend, "friend_near")
    assert friend.closeness == 58 and "没去" in friend.recent[-1]
    await life.at("2026-12-28T22:01")
    assert friend.last_contact is None and life.store.need(Friend, "friend_near").last_contact is None


async def test_refusal_is_final_no_matter_how_often_asked(life, persona):
    await life.run_until("2026-12-28T18:30")
    dice = Dice(0.99)
    life.retention = Retention(life.store, life.clock, dice)
    assert life.retention.decide(persona.id, "private-1", 1, 50).verdict == "go"
    dice.value = 0.0
    again = life.retention.decide(persona.id, "private-1", 2, 50)
    assert again.verdict == "go" and not again.first_time
    assert len(life.store.all(StayDecision, persona.id)) == 1
    assert life.retention.decide(persona.id, "private-1", 3, 50).verdict == "stay", "急事除外"


async def test_staying_midway_keeps_only_what_already_happened(life, persona, config):
    life.models.answers["Settlement"] = settled(["看展"])
    config.absence.mode = "soft"
    await life.run_until("2026-12-28T20:00")
    Retention(life.store, life.clock, Dice(0.0)).decide(persona.id, "private-1", 1, 50, "current")
    await life.at("2026-12-28T22:01")
    event = life.store.all(Event, persona.id)[0]
    assert event.status == "cut_short" and [item.title for item in event.episodes] == ["伞"]
    assert "塑料花" not in event.outline
    assert all(photo.status == "dropped" for photo in life.store.all(Photo, persona.id))


async def test_tied_down_part_is_picked_by_what_the_user_means(life, persona):
    await life.run_until("2026-12-28T18:30")
    pick = life.retention.decide
    assert pick(persona.id, "x", 0, 50, "upcoming").block.title == "看展"
    assert pick(persona.id, "x", 0, 50, "current").block.title == "画图"


async def test_being_kept_up_pushes_sleep_back_an_hour(life, persona):
    await life.run_until("2026-12-29T00:00", minutes=20)
    result = Retention(life.store, life.clock, Dice(0.0)).decide(persona.id, "private-1", 0, 50)
    assert result.block.kind == "sleep"
    await life.at("2026-12-29T01:00")
    assert (await current(life, persona)).title == "晚点再睡"
    await life.at("2026-12-29T01:31")
    assert (await current(life, persona)).kind == "sleep" and life.absence.closed


# ------------------------------------------------ 不在


async def test_reply_tool_is_blocked_while_away_and_unread_is_revisited(life, persona):
    await life.run_until("2026-12-28T19:01", minutes=5)
    assert life.absence.closed and life.host.rules == {"personae-away": "global"}
    assert await life.absence.covers("private-1")
    seen = life.hand()
    life.absence.note_unread("private-1", seen)
    life.absence.note_unread("group-1", seen)
    life.host.messages = {"private-1": [{"at": seen.timestamp()}], "group-1": [{"at": seen.timestamp()}]}
    await life.run_until("2026-12-28T22:05", minutes=5)
    assert not life.absence.closed and not life.host.rules
    assert [item["stream_id"] for item in life.host.triggers] == ["private-1"], "群里没被点名的闲聊不回看"


async def test_never_silent_longer_than_the_cap(life, persona, config):
    config.absence.max_silence_minutes = 45
    await life.run_until("2026-12-28T19:01", minutes=5)
    longest = timedelta()
    while life.hand().hour < 22:
        await life.step()
        if life.absence.closed:
            longest = max(longest, life.hand() - life.absence.closed_since)
        life.hand.forward(minutes=1)
    assert timedelta(minutes=30) < longest <= timedelta(minutes=45)


async def test_glancing_opens_now_and_then(life, persona):
    await life.run_until("2026-12-28T07:40", minutes=5)
    states = []
    while life.hand().hour < 12:
        await life.step()
        states.append(life.absence.closed)
        life.hand.forward(minutes=1)
    openings = sum(before and not after for before, after in zip(states, states[1:], strict=False))
    assert openings >= 4


async def test_soft_mode_never_blocks(life, persona, config):
    config.absence.mode = "soft"
    await life.run_until("2026-12-28T20:00", minutes=10)
    assert not life.absence.closed and not life.host.rules


async def test_excluded_chats_are_never_blocked(life, persona, config):
    config.chat.excluded_stream_ids = ["private-1"]
    await life.run_until("2026-12-28T19:05", minutes=5)
    assert life.host.rules == {"personae-away:group-1": {"session_id": "group-1"}}
    assert not await life.absence.covers("private-1") and await life.absence.covers("group-1")


# ------------------------------------------------ 分享


async def test_nothing_is_volunteered_without_a_chosen_chat(life, persona):
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T23:00")
    assert life.host.triggers == []


def calm(life):
    """没有哪一刻非当场说不可。"""
    episodes = woven()("", "")["episodes"]
    life.models.answers["Weave"] = woven(episodes=[{**item, "urge": 1} for item in episodes])


async def test_irresistible_moment_is_shared_while_it_is_happening(life, persona, config):
    config.sharing.stream_ids = ["private-1"]
    config.absence.mode = "soft"
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T20:35")
    assert len(life.host.triggers) == 1
    intent = life.host.triggers[0]["intent"]
    assert "塑料花" in intent and "send_life_photo" in intent and "没有按钮" not in intent
    await life.run_until("2026-12-28T23:20")
    assert len(life.host.triggers) == 1, "同一件事不再主动提第二次"


async def test_story_is_offered_after_it_ends_and_only_once(life, persona, config):
    calm(life)
    config.sharing.stream_ids = ["private-1"]
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T23:20")
    shares = [item for item in life.host.triggers if item["reason"] == "生活里刚发生的事"]
    assert len(shares) == 1 and "没有按钮" in shares[0]["intent"]


async def test_unanswered_share_is_not_followed_by_another(life, persona, config):
    config.sharing.stream_ids = ["private-1"]
    now = life.hand()
    life.store.set_fact(persona.id, "share_ledger", {"day": "2026-12-27", "count": 1, "last": now.timestamp() - 90000,
                                                     "streams": {"private-1": now.timestamp() - 90000}})
    life.host.messages["private-1"] = [{"at": now.timestamp() - 80000, "mine": True}]
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T23:20")
    assert not [item for item in life.host.triggers if item["reason"] == "生活里刚发生的事"]


async def test_quiet_hours_hold_the_story_until_morning(life, persona, config):
    config.sharing.stream_ids = ["private-1"]
    config.sharing.quiet_start = "21:00"
    calm(life)
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T23:00")
    assert not life.host.triggers
    await life.run_until("2026-12-29T13:00")
    assert [item["stream_id"] for item in life.host.triggers] == ["private-1"]
    assert "你昨天遇到一件事" in life.host.triggers[0]["intent"]


# ------------------------------------------------ 回忆与便条


def test_recall_finds_the_right_year_and_friend(life, persona):
    found = life.recall.search(persona, life.hand(), "口琴 没收")
    assert "口琴" in found[0].text and found[0].start_year == 2020
    assert all("周渡" in item.people or "周渡" in item.title
               for item in life.recall.search(persona, life.hand(), "", friend="周渡"))
    assert {item.start_year for item in life.recall.search(persona, life.hand(), "", year=2020, limit=9)} == {2020}
    assert life.recall.search(persona, life.hand(), "火星 殖民地") == []


def test_note_goes_last_and_leaves_the_rest_untouched():
    items = [{"item_type": "SystemMessageItem"}, {"item_type": "UserMessageItem"}]
    changed = append_note({"items": items, "item_schema_version": 1, "session_id": "x"}, "便条")
    assert changed["items"][:2] == items and changed["items"][2]["parts"][0]["text"] == "便条"
    assert len(items) == 2
    with pytest.raises(ValueError, match="版本"):
        append_note({"items": items, "item_schema_version": 9}, "便条")


async def test_leaving_soon_is_mentioned(life, persona):
    await life.run_until("2026-12-28T18:50")
    note = life.injection.planner_note(life.engine.context(persona), False)
    assert "19:00 就要去看展了" in note and "ask_to_stay" in note
    assert date(2026, 12, 28) == life.clock.day_of(life.hand())
