"""访谈没有数量上限：只有采访者觉得够了，或作者说够了，才会结束。"""

from datetime import date

import pytest

from personae_plugin.personae.genesis.builder import Builder
from personae_plugin.personae.genesis.interview import FACT_BATCH, ask_next, collect_facts
from personae_plugin.personae.jobs import Jobs, Progress
from personae_plugin.personae.llm import HostModels, ModelError
from personae_plugin.personae.models import FollowUp, Persona

from actor import Actor, ActorHost
from conftest import FakeModels
from test_page import ANSWERS, body, finish, life, page  # noqa: F401


@pytest.fixture
async def talking(page, store):  # noqa: F811
    made = (await page.create(""))["id"]
    page.save_interview(body(made, answers=ANSWERS))
    return made


async def next_round(page, persona_id, *, insist=False, answers=()):  # noqa: F811
    replies = [{"index": index, "answer": answer} for index, answer in answers]
    page.save_interview(body(persona_id, answers=ANSWERS, replies=replies))
    page.start_follow_ups(body(persona_id, insist=insist))
    await finish(page, persona_id)
    return page.interview(persona_id)


async def test_model_decides_when_it_has_heard_enough(page, talking):  # noqa: F811
    seen = [await next_round(page, talking) for _ in range(4)]
    assert [item["interview_over"] for item in seen] == [False, False, False, True]
    assert [item["round"] for item in seen[-1]["follow_ups"]] == [1, 1, 2, 3]
    assert "可以动笔" in seen[-1]["interview_note"]


async def test_author_can_go_on_after_the_model_is_satisfied(page, talking):  # noqa: F811
    for _ in range(4):
        await next_round(page, talking)
    for extra in range(1, 4):
        state = await next_round(page, talking, insist=True)
        assert not state["interview_over"] and state["follow_ups"][-1]["round"] == 3 + extra


async def test_no_limit_on_the_number_of_rounds(page, talking):  # noqa: F811
    curious = FakeModels()
    curious.answers["NextRound"] = lambda _s, user: {"questions": [f"第 {user.count('追问：')} 个新问题"], "note": "还想听"}
    page._models = curious
    for _ in range(60):
        state = await next_round(page, talking)
    assert len(state["follow_ups"]) == 60 and not state["interview_over"]


async def test_author_can_stop_at_any_point(page, talking, store):  # noqa: F811
    await next_round(page, talking)
    page.save_interview(body(talking, answers=ANSWERS, replies=[{"index": 0, "answer": "2018 年"}]))
    page.start_dossier(body(talking))
    await finish(page, talking)
    dossier = store.need(Persona, talking).dossier
    assert "从泉州搬到杭州是哪一年：2018 年" in dossier.facts
    assert not any("谁先提出来" in fact for fact in dossier.facts), "没回答的不算说过"


async def test_each_round_hears_everything_and_knows_what_was_skipped(page, talking):  # noqa: F811
    await next_round(page, talking)
    models = FakeModels()
    models.answers["NextRound"] = lambda _s, _u: {"questions": ["新问题"], "note": ""}
    page._models = models
    await next_round(page, talking, answers=[(0, "2018 年，夏天")])
    heard = models.calls[0]["user"]
    assert "2018 年，夏天" in heard and "追问：是谁先提出来的？\n答：（跳过了）" in heard and "泉州" in heard


async def test_repeating_a_question_is_not_accepted():
    models = FakeModels()
    asked = [FollowUp(question="那把口琴，后来去了哪里？")]
    models.answers["NextRound"] = lambda _s, _u: {"questions": ["那把口琴后来去了哪里"]}
    with pytest.raises(ModelError, match="已经问过了"):
        await ask_next(models, ANSWERS, asked, "", False)
    models.answers["NextRound"] = lambda _s, _u: {"enough": True, "note": "够了"}
    assert (await ask_next(models, ANSWERS, asked, "", False)).enough
    with pytest.raises(ModelError, match="作者还想继续"):
        await ask_next(models, ANSWERS, asked, "", True)


async def test_long_interviews_keep_every_fact():
    host = ActorHost(Actor())
    long = [FollowUp(question=f"问题 {index}？", answer=f"回答 {index}") for index in range(100)]
    steps = []
    facts = await collect_facts(HostModels(host, lambda step: step), ANSWERS, long, lambda done, total: steps.append((done, total)))
    assert all(f"问题 {index}：回答 {index}" in facts for index in range(100))
    assert len(host.prompts) == steps[-1][1] == -(-(100 + 4) // FACT_BATCH)


async def test_facts_reach_the_life_story_but_not_the_interpreter(store, persona):
    persona.dossier.facts = ["2018 年在渡口弄丢了外婆的银镯子"]
    store.put(persona)
    host = ActorHost(Actor())
    fresh = store.put(Persona(created_at=persona.created_at, dossier=persona.dossier, dossier_approved=True))
    await Builder(store, HostModels(host, lambda step: step), lambda: date(2026, 12, 28)).build(
        fresh.id, Progress(store, fresh.id, "build", "写"))
    writing = [prompt for prompt in host.prompts if any(mark in prompt for mark in ("人生纲要，之后", "仍有往来的朋友", "活生生的人", "日后回忆的依据"))]
    assert len(writing) == len(host.prompts) and all("银镯子" in prompt for prompt in writing)


async def test_interview_closes_once_writing_has_begun(page, persona, store):  # noqa: F811
    made = (await page.create(""))["id"]
    page.save_interview(body(made, answers=ANSWERS))
    page.start_dossier(body(made))
    await finish(page, made)
    page.save_dossier(body(made, dossier=page.interview(made)["dossier"], approve=True))
    page.start_build(body(made))
    await finish(page, made)
    for again in (page.start_follow_ups, page.start_dossier):
        with pytest.raises(ValueError, match="已经按现在的档案"):
            again(body(made))


async def test_saving_the_dossier_keeps_facts_unless_they_were_edited(page, talking, store):  # noqa: F811
    page.start_dossier(body(talking))
    await finish(page, talking)
    dossier = page.interview(talking)["dossier"]
    before = store.need(Persona, talking).dossier.facts
    assert before
    page.save_dossier(body(talking, dossier={**dossier, "facts": []}, approve=True))
    assert store.need(Persona, talking).dossier.facts == before
    page.save_dossier(body(talking, dossier=dossier, facts=["只留这一条", ""]))
    assert store.need(Persona, talking).dossier.facts == ["只留这一条"]


async def test_characters_from_the_first_version_still_open(page, store, hand):  # noqa: F811
    old = store.put(Persona(created_at=hand(), answers=ANSWERS))
    text = store.need(Persona, old.id).model_dump(mode="json")
    for key in ("interview_over", "interview_note"):
        del text[key]
    text["follow_ups"] = [{"question": "旧问题？", "answer": "旧回答"}]
    store.put(Persona.model_validate(text))
    Jobs(store)
    state = await next_round(page, old.id)
    assert [item["round"] for item in state["follow_ups"]] == [0, 1, 1] and state["follow_ups"][0]["answer"] == "旧回答"
