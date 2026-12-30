"""插件入口：Hook 与工具在真实对象上的行为。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

import personae_plugin
from personae_plugin.personae.chat.injection import Injection
from personae_plugin.personae.chat.streams import Streams
from personae_plugin.personae.models import Block, LongPlan, Photo

from life_kit import Life, settled

PLANNER = {"items": [], "item_schema_version": 1, "tool_definitions": [], "session_id": "private-1"}
REPLYER = {"session_id": "private-1", "request_type": "maisaka.replyer", "match_text": "你会吹口琴吗", "reply_reason": "", "extra_prompt": "原有要求"}


@pytest.fixture
def plugin(store, clock, hand, config, persona):
    """跳过需要 Runner 的装配，把测试用的部件直接接上去。"""
    life = Life(store, clock, hand, config)
    made = personae_plugin.create_plugin()
    made._plugin_config_instance = config
    type(made).config = property(lambda self: config)
    made._ctx = SimpleNamespace(send=life.host, plugin_id="x")
    made.life = life
    made._store, made._clock, made._plans = store, clock, life.plans
    made._recall, made._retention, made._absence = life.recall, life.retention, life.absence
    made._streams, made._photos, made._engine = Streams(life.host, lambda: config), life.photos, life.engine
    made._injection = Injection(store, clock, life.recall)
    yield made
    del type(made).config


def test_every_declared_page_binding_exists():
    import json

    page = json.loads((Path(personae_plugin.__file__).parent / "webui.json").read_text("utf-8"))["pages"][0]
    apis = {item["name"] for item in personae_plugin.create_plugin().get_components() if item["type"] == "API"}
    assert {item["api"] for group in ("queries", "actions") for item in page[group].values()} == apis


async def test_replyer_gets_the_matching_memory(plugin):
    await plugin.life.run_until("2026-12-28T13:30")
    result = await plugin.on_replyer_request(**REPLYER)
    extra = result["modified_kwargs"]["extra_prompt"]
    assert extra.startswith("原有要求") and "捡到一把口琴" in extra and "画图" in extra


async def test_reply_is_aborted_while_away_but_other_writing_is_not(plugin):
    await plugin.life.run_until("2026-12-28T19:05", minutes=5)
    assert (await plugin.on_replyer_request(**REPLYER))["action"] == "abort"
    assert (await plugin.on_replyer_request(**{**REPLYER, "request_type": "plugin.replyer"})) == {"action": "continue"}
    note = (await plugin.on_planner_request(**PLANNER))["modified_kwargs"]["items"][-1]["parts"][0]["text"]
    assert "没有在看手机" in note and "看展" in note


async def test_emergency_gets_through_while_away(plugin):
    life = plugin.life
    await life.run_until("2026-12-28T19:05", minutes=5)
    seen = life.hand()
    life.host.messages["private-1"] = [{"at": seen.timestamp()}]
    await plugin.on_planner_request(**PLANNER)
    ignored = await plugin.ask_to_stay(urgency=2, about="current", stream_id="private-1")
    assert not ignored["success"] and life.absence.closed
    heard = await plugin.ask_to_stay(urgency=3, about="current", stream_id="private-1")
    assert heard["success"] and not life.absence.closed and not life.host.rules
    assert [item["stream_id"] for item in life.host.triggers] == ["private-1"], "马上把未读递回去"
    assert (await plugin.on_replyer_request(**REPLYER))["action"] == "continue"


async def test_excluded_chat_is_left_alone(plugin, config):
    config.chat.excluded_stream_ids = ["private-1"]
    await plugin.life.run_until("2026-12-28T19:05", minutes=5)
    assert await plugin.on_planner_request(**PLANNER) == {"action": "continue"}
    assert await plugin.on_replyer_request(**REPLYER) == {"action": "continue"}
    assert not (await plugin.recall_my_life(query="口琴", stream_id="private-1"))["success"]


async def test_recall_admits_not_remembering(plugin):
    found = await plugin.recall_my_life(query="口琴", stream_id="private-1")
    assert "天台捡到一把口琴" in found["content"]
    assert "不要编造" in (await plugin.recall_my_life(query="火星 殖民地", stream_id="private-1"))["content"]


async def test_planning_ahead_from_chat(plugin, store, persona):
    trip = {"title": "去成都", "kind": "trip", "start_date": "2027-01-02", "end_date": "2027-01-04", "city": "成都", "stream_id": "private-1"}
    assert "没有：网友小明" in (await plugin.plan_ahead(**trip, friends="网友小明"))["content"]
    assert "没有记下来" in (await plugin.plan_ahead(**{**trip, "start_date": "明天"}))["content"]
    assert (await plugin.plan_ahead(**trip, friends="苏苓"))["success"]
    assert store.all(LongPlan, persona.id)[0].companions == ["friend_far"]
    assert "去成都" in (await plugin.my_plans(stream_id="private-1"))["content"]


async def test_photo_is_sent_only_once_it_exists(plugin, store, persona):
    life = plugin.life
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T20:00")
    photo = store.all(Photo, persona.id)[0]
    assert "没有这张照片" in (await plugin.send_life_photo(photo.id, stream_id="private-1"))["content"]
    await life.run_until("2026-12-28T22:05")
    sent = await plugin.send_life_photo(photo.id, stream_id="private-1")
    assert sent["success"] and life.host.images[0][0] == "private-1"
    assert store.all(Block, persona.id)
