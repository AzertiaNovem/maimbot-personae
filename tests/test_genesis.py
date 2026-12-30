from datetime import date

import pytest

from personae_plugin.personae.genesis.builder import Builder, year_spans
from personae_plugin.personae.genesis.interview import missing_answers, validate_birth
from personae_plugin.personae.jobs import Jobs, Progress
from personae_plugin.personae.llm import ModelError
from personae_plugin.personae.models import Dossier, Friend, Persona, YearRecord

from conftest import FakeModels

TODAY = date(2026, 12, 28)


def outline(_system, _user):
    return {
        "chapters": [{"start_year": 2020, "end_year": 2023, "theme": "小", "place": "泉州"},
                     {"start_year": 2024, "end_year": 2026, "theme": "大", "place": "杭州"}],
        "threads": ["一把口琴"],
    }


def roster(_system, _user):
    return {
        "friends": [{"name": "周渡", "met_year": 2022, "channel": "both", "city": "杭州", "sketch": "同桌"},
                    {"name": "阿鳐", "met_year": 2025, "channel": "online", "city": "哈尔滨", "needs_travel": True, "sketch": "网友"}],
    }


def friend(_system, _user):
    return {"how_met": "初次见面是在天台。" * 12, "getting_along": "互相损，又互相惦记。" * 6, "relation": "旧同桌",
            "closeness": 70, "shared_memories": ["2022 一起逃课", "2023 看海"]}


def year(_system, _user):
    moment = {"when": "春天", "did": "放风筝", "people": ["妈妈"]}
    return {"title": "平常的一年", "summary": "没什么大事", "moments": [moment] * 3}


@pytest.fixture
def draft(store, hand) -> Persona:
    dossier = Dossier(name="小夏", birth_date="2020-03-01", city="杭州", occupation="小学生", nature="安静", friend_count=2)
    return store.put(Persona(created_at=hand(), dossier=dossier, dossier_approved=True))


def test_every_year_gets_its_own_record():
    assert year_spans(2004, 2026) == [(value, value) for value in range(2004, 2027)]


def test_long_lives_merge_only_the_early_years():
    spans = year_spans(1526, 2026)
    assert len(spans) == 60
    assert spans[0][0] == 1526 and spans[-1] == (2026, 2026)
    assert spans[-30:] == [(value, value) for value in range(1997, 2027)]
    assert all(after[0] == before[1] + 1 for before, after in zip(spans, spans[1:], strict=False))


async def test_build_writes_outline_friends_and_every_year(store, draft):
    models = FakeModels()
    models.answers = {"LifeOutline": outline, "Roster": roster, "Portrait": friend, "Year": year}
    await Builder(store, models, lambda: TODAY).build(draft.id, Progress(store, draft.id, "build", "写"))
    assert [item.start_year for item in store.all(YearRecord, draft.id)] == list(range(2020, 2027))
    assert {item.name for item in store.all(Friend, draft.id)} == {"周渡", "阿鳐"}
    assert store.need(Persona, draft.id).status == "ready"
    prompts = {call["user"].rsplit("现在写：", 1)[1][:4]: call["user"] for call in models.of("Year")}
    assert "阿鳐" not in prompts["2024"], "还没认识的朋友不能出现在那一年的材料里"
    assert "阿鳐" in prompts["2025"]


async def test_interrupted_build_resumes_without_rewriting(store, draft):
    models = FakeModels()
    written = []

    def flaky(system, user):
        if len(written) == 3:
            raise ModelError("断线")
        written.append(1)
        return year(system, user)

    models.answers = {"LifeOutline": outline, "Roster": roster, "Portrait": friend, "Year": flaky}
    builder = Builder(store, models, lambda: TODAY)
    jobs = Jobs(store)
    jobs.start(draft.id, "build", "写", lambda progress: builder.build(draft.id, progress))
    await jobs.wait(draft.id)
    assert jobs.status(draft.id)["status"] == "failed" and "断线" in jobs.status(draft.id)["error"]
    kept = [item.id for item in store.all(YearRecord, draft.id)]
    assert len(kept) == 3

    models.answers["Year"] = year
    jobs.start(draft.id, "build", "写", lambda progress: builder.build(draft.id, progress))
    await jobs.wait(draft.id)
    assert [item.id for item in store.all(YearRecord, draft.id)][:3] == kept
    assert len(models.of("LifeOutline")) == 1 and len(models.of("Portrait")) == 2


async def test_roster_is_retried_without_redoing_the_chapters(store, draft):
    models = FakeModels()

    def timeout(_system, _user):
        raise ModelError("触发硬超时")

    models.answers = {"LifeOutline": outline, "Roster": timeout, "Portrait": friend, "Year": year}
    builder = Builder(store, models, lambda: TODAY)
    with pytest.raises(ModelError):
        await builder.build(draft.id, Progress(store, draft.id, "build", "写"))
    models.answers["Roster"] = roster
    await builder.build(draft.id, Progress(store, draft.id, "build", "写"))
    assert len(models.of("LifeOutline")) == 1 and {item.name for item in store.all(Friend, draft.id)} == {"周渡", "阿鳐"}


async def test_friend_cannot_appear_before_they_met(store, draft):
    models = FakeModels()
    models.answers = {"LifeOutline": outline, "Roster": roster, "Portrait": friend, "Year": year}
    builder = Builder(store, models, lambda: TODAY)
    await builder.build(draft.id, Progress(store, draft.id, "build", "写"))
    record = store.all(YearRecord, draft.id)[0]
    models.answers["Year"] = lambda system, user: {
        "title": "错", "summary": "错", "moments": [{"when": "春", "did": "玩", "people": ["阿鳐"]}] * 3}
    with pytest.raises(ModelError, match="还没认识"):
        await builder.write_year(draft.id, (2020, 2020), record)


def test_running_job_is_marked_interrupted_after_restart(store, draft):
    Progress(store, draft.id, "build", "写")
    assert Jobs(store).status(draft.id)["status"] == "interrupted"


def test_required_answers_and_birthday():
    assert "它叫什么名字？" in missing_answers({})
    with pytest.raises(ValueError, match="格式"):
        validate_birth({"birth_date": "去年"}, TODAY)
    with pytest.raises(ValueError, match="早于"):
        validate_birth({"birth_date": "2030-01-01"}, TODAY)
