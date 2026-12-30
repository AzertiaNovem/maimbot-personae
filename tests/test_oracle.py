from random import Random

import inspect

import pytest

from personae_plugin.personae.life.context import gather
from personae_plugin.personae.life.weaver import Weaver
from personae_plugin.personae.llm import ModelError
from personae_plugin.personae.models import BasicProfile, Block, EventSeed
from personae_plugin.personae.oracle.caster import cast
from personae_plugin.personae.oracle.deck import DECK, OMENS
from personae_plugin.personae.oracle.interpreter import Scene, read

from conftest import FakeModels
from life_kit import seed, woven

SCENE = Scene(time_of_day="晚上", place_kind="文娱场所", accompanied=True, minutes=180)


def test_deck_is_complete_and_unique():
    assert len(DECK) == 78 == len({card.name for card in DECK})
    assert len(OMENS) == len(set(OMENS)) >= 100
    assert all(card.upright and card.reversed for card in DECK)


def test_casts_vary_and_never_repeat_a_card():
    rng = Random(0)
    casts = [cast(rng) for _ in range(300)]
    assert all(len({card.name for card in item.cards}) == 3 and len(set(item.omens)) == 3 for item in casts)
    assert len({card.name for item in casts for card in item.cards}) == 78
    turned = sum(card.reversed for item in casts for card in item.cards) / 900
    assert 0.44 < turned < 0.56


async def test_interpreter_only_ever_sees_the_business_card(persona, hand):
    models = FakeModels()
    models.answers["EventSeed"] = seed
    profile = BasicProfile.of(persona.dossier, hand().date())
    await read(models, cast(Random(1)), profile, SCENE, taboos=persona.dossier.taboos, intensity="适中", temperature=1.0)
    prompt = models.calls[0]["system"] + models.calls[0]["user"]
    assert "林见夏" in prompt and "城市规划" in prompt and "医院" in prompt
    for secret in ("周渡", "阿鳐", "苏苓", "口琴", "天台那年", "泉州", "嘴硬心软", "课程设计"):
        assert secret not in prompt
    # 接口本身就没有地方放履历或朋友。
    assert set(inspect.signature(read).parameters) == {
        "models", "cast", "profile", "scene", "taboos", "intensity", "temperature"}
    assert set(BasicProfile.__dataclass_fields__) == {"name", "age", "gender", "occupation", "city", "nature"}


@pytest.fixture
def weave(store, clock, plans, persona, hand):
    hand.set("2026-12-28T19:01")
    evening = store.put(Block(persona_id=persona.id, day=hand().date(), start=clock.at(hand().date(), "19:00"),
                              end=clock.at(hand().date(), "22:00"), kind="social", title="看展", place_kind="文娱场所",
                              company=["friend_near"], company_mode="in_person", status="ongoing"))

    async def run(irreversible_allowed=False, **changes):
        models = FakeModels()
        models.answers["Weave"] = woven(**changes)
        return await Weaver(models, clock, plans).weave(
            gather(store, clock, plans, persona, hand()), evening, cast(Random(1)), EventSeed.model_validate(seed("", "")),
            allow_irreversible=irreversible_allowed, max_photos=1)

    return run


async def test_weave_keeps_the_bones(weave):
    result = await weave()
    assert [episode.title for episode in result.event.episodes] == ["伞", "浇水", "电梯"]
    assert len(result.photos) == 1 and result.photos[0].taken_at == result.event.episodes[1].at


async def test_smoothed_over_bone_is_rejected(weave):
    with pytest.raises(ModelError, match="一字不差"):
        await weave(bones=[{"index": 1, "quote": "大家开心地看完了展览"}, {"index": 2, "quote": "天台上有人在给塑料花浇水"},
                           {"index": 3, "quote": "电梯停在一层没有按钮的楼"}])
    with pytest.raises(ModelError, match="没有给出原句"):
        await weave(bones=[{"index": 1, "quote": "同行的人把伞落在末班车上"}])


async def test_distant_friend_cannot_walk_in(weave):
    with pytest.raises(ModelError, match="苏苓 在外地"):
        await weave(participants=[{"friend_id": "friend_far", "presence": "in_person"}])
    assert await weave(participants=[{"friend_id": "friend_far", "presence": "online"}])


async def test_irreversible_events_need_permission(weave):
    with pytest.raises(ModelError, match="无法挽回"):
        await weave(irreversible=True)
    assert await weave(irreversible_allowed=True, irreversible=True)


async def test_episodes_must_fall_inside_the_block_in_order(weave):
    late = woven()("", "")["episodes"]
    late[0]["at"] = "22:30"
    with pytest.raises(ModelError, match="19:0. 到 22:00"):
        await weave(episodes=late)
