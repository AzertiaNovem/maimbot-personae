"""页面服务：从访谈到启用的规则，以及不剧透。"""

from types import SimpleNamespace

import json

import pytest

from personae_plugin.personae.jobs import Jobs
from personae_plugin.personae.life.appointments import DateDraft
from personae_plugin.personae.llm import HostModels
from personae_plugin.personae.models import Friend, LongPlan, Persona, YearRecord
from personae_plugin.personae.page import PageService

from actor import Actor, ActorHost
from life_kit import Life, settled

ANSWERS = {"name": "林见夏", "birth_date": "2018-05-17", "places": "泉州", "occupation": "小学生", "temperament": "慢热", "friend_count": "2"}


class Current:
    async def get_current(self):
        return {"name": "", "personality": "温柔", "behavior_style": "", "reply_style": "简短"}


@pytest.fixture
def life(store, clock, hand, config, persona) -> Life:
    return Life(store, clock, hand, config)


@pytest.fixture
def page(life, store, clock) -> PageService:
    models = HostModels(ActorHost(Actor()), lambda step: step)
    return PageService(SimpleNamespace(personality=Current()), store, models, Jobs(store), clock, life.plans, life.engine,
                       life.photos, life.bonds, life.appointments, life.streams, lambda: [])


def body(persona_id: str, **more) -> str:
    return json.dumps({"persona_id": persona_id, **more}, ensure_ascii=False)


async def finish(page: PageService, persona_id: str) -> None:
    await page._jobs.wait(persona_id)
    assert page.job(persona_id)["job"]["status"] == "done", page.job(persona_id)


async def test_interview_to_activation(page, store):
    made = (await page.create(""))["id"]
    with pytest.raises(ValueError, match="还有必答的问题"):
        page.start_follow_ups(body(made))
    page.save_interview(body(made, answers=ANSWERS))
    page.start_follow_ups(body(made))
    await finish(page, made)
    assert store.need(Persona, made).host_persona == "温柔\n简短" and page.interview(made)["follow_ups"]
    page.start_dossier(body(made))
    await finish(page, made)
    dossier = page.interview(made)["dossier"]
    assert dossier["birth_date"] == "2018-05-17" and dossier["friend_count"] == 2
    with pytest.raises(ValueError, match="先确认"):
        page.start_build(body(made))
    page.save_dossier(body(made, dossier=dossier, approve=True))
    with pytest.raises(ValueError, match="还没写完"):
        page.activate(body(made))
    page.start_build(body(made))
    with pytest.raises(ValueError, match="正在写"):
        page.save_dossier(body(made, dossier=dossier))
    await finish(page, made)
    page.activate(body(made))
    assert store.active_persona().id == made and len(store.all(YearRecord, made)) == 9
    with pytest.raises(ValueError, match="不能再改生日"):
        page.save_dossier(body(made, dossier={**dossier, "birth_date": "2010-01-01"}))


async def test_editing_and_rewriting_a_year(page, store, persona):
    record = store.all(YearRecord, persona.id)[0]
    page.save_year(body(persona.id, id=record.id, title="改过", summary="新的", moments=[{"when": "春", "did": "种树"}]))
    assert store.need(YearRecord, record.id).moments[0].did == "种树"
    record.source = "lived"
    store.put(record)
    with pytest.raises(ValueError, match="只能手动修改"):
        page.rewrite_year(body(persona.id, id=record.id))


async def test_saving_a_friend_keeps_what_life_has_added(page, store, persona):
    friend = store.need(Friend, "friend_near")
    friend.recent = ["昨天一起吃面"]
    store.put(friend)
    page.save_friend(body(persona.id, friend={**friend.model_dump(mode="json"), "closeness": 90, "recent": []}))
    saved = store.need(Friend, "friend_near")
    assert saved.closeness == 90 and saved.recent == ["昨天一起吃面"]


async def test_removed_friend_leaves_plans_and_coming_parts(page, life, store, persona, hand):
    await life.at("2026-12-28T05:30")
    page.save_plan(body(persona.id, draft={"title": "爬山", "start_date": "2027-01-02", "end_date": "2027-01-02",
                                           "companions": ["friend_near"]}))
    page.remove_friend(body(persona.id, id="friend_near"))
    assert store.all(LongPlan, persona.id)[0].companions == []
    evening = next(item for item in page.today(persona.id)["blocks"] if item["title"] == "看展")
    assert evening["company"] == [] and evening["company_mode"] == "none"
    await life.run_until("2026-12-28T22:10")
    assert store.fact("", "life_error") is None


async def test_page_does_not_spoil_the_evening(page, life, persona):
    life.models.answers["Settlement"] = settled(["看展"])
    await life.run_until("2026-12-28T20:00")
    card = page.today(persona.id)["events"][0]
    text = json.dumps(card, ensure_ascii=False)
    assert card["coming"] == 2 and card["title"] == "看展" and card["seed"] is None
    assert "塑料花" not in text and "没有按钮" not in text
    await life.at("2026-12-28T22:01")
    card = page.today(persona.id)["events"][0]
    assert card["title"] == "天台的塑料花" and card["seed"]["bones"] and card["photos"][0]["status"] == "ready"


async def test_replanning_keeps_what_has_happened(page, life, store, persona):
    await life.run_until("2026-12-28T13:30")
    before = [item["title"] for item in page.today(persona.id)["blocks"] if item["status"] == "done"]
    await page.replan(body(persona.id))
    await life.step()
    blocks = page.today(persona.id)["blocks"]
    assert [item["title"] for item in blocks][:len(before)] == before
    times = [(item["from"], item["to"]) for item in blocks]
    assert all(first[1] == second[0] for first, second in zip(times, times[1:], strict=False)), times


async def test_deleting_the_living_persona_stops_its_life(page, life, store, persona):
    await life.at("2026-12-28T05:30")
    await page.remove(body(persona.id))
    assert store.active_persona() is None and store.personas() == []
    await life.at("2026-12-28T19:30")
    assert not life.absence.closed and not life.host.rules


async def test_bond_page_edits_only_what_the_user_may_write(page, life, store, persona, config, hand):
    assert (await page.bonds(persona.id))["bonds"] == []
    config.sharing.stream_ids = ["private-1"]
    bond = life.bonds.ensure(persona.id, "private-1")
    bond.seen_pattern, bond.shared = "爱开玩笑", ["一起看过片"]
    store.put(bond)
    page.save_bond(body(persona.id, id=bond.id, name="小明", tempo="经常", meeting="in_story", seen_pattern="改不了"))
    shown = (await page.bonds(persona.id))["bonds"][0]
    assert (shown["name"], shown["pace"], shown["seen_pattern"], shown["shared"]) == ("小明", "经常", "爱开玩笑", ["一起看过片"])
    with pytest.raises(ValueError):
        page.save_bond(body(persona.id, id=bond.id, tempo="每分钟"))
    page.observe(body(persona.id, id=bond.id))
    await page._jobs.wait(persona.id)
    assert "聊得还太少" in page.job(persona.id)["job"]["error"]
    draft = DateDraft(activity="听歌", day=hand().date(), start="12:10", end="12:50")
    item = life.appointments.add(persona.id, "private-1", draft, hand(), proposed_by="user")
    page.cancel_date(body(persona.id, id=item.id))
    assert (await page.bonds(persona.id))["bonds"][0]["dates"][0]["status"] == "declined"
    with pytest.raises(ValueError, match="不作数"):
        page.cancel_date(body(persona.id, id=item.id))
