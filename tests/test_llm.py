from types import SimpleNamespace

from pydantic import BaseModel, Field
import pytest

from personae_plugin.personae.llm import HostModels, ModelError, parse_json


class Shape(BaseModel):
    title: str = Field(min_length=2)
    count: int = 0


class Scripted:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.requests = []
        self.llm = self

    async def get_available_models(self):
        return ["planner", "replyer", "utils"]

    async def generate(self, prompt, **options):
        self.requests.append((prompt, options))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"success": True, "response": reply} if isinstance(reply, str) else reply


def ask(ctx, route="utils", **options):
    return HostModels(ctx, lambda step: route).structured("weaver", "系统", "用户", Shape, **options)


@pytest.mark.parametrize("text", [
    '{"title": "好的", "count": 1}',
    '当然，结果如下：\n```json\n{"title": "好的", "count": 1}\n```\n希望有帮助！',
    '<think>先想 {"title": "草稿"}</think>{"title": "好的", "count": 1} 以上。',
    '{"title": "好的", "count": 1,}',
])
def test_usual_ways_models_wrap_json(text):
    assert parse_json(text) == {"title": "好的", "count": 1}


def test_unescaped_quotes_are_repaired():
    assert "好的" in parse_json('{"title": "他说"好的"就走了", "count": 1}')["title"]


async def test_problems_are_sent_back_once_and_named():
    ctx = Scripted('{"title": "短"}', '{"title": "够长了"}')
    assert (await ask(ctx)).title == "够长了"
    retry = ctx.requests[1][0]
    assert [item["role"] for item in retry] == ["system", "user", "assistant", "user"] and "title" in retry[-1]["content"]
    assert ctx.requests[0][1]["timeout_ms"] >= 30 * 60_000, "不能比用户在 MaiBot 里调高的硬超时更早放弃"


async def test_custom_check_and_giving_up():
    ctx = Scripted('{"title": "不合适"}', '{"title": "还是不合适"}')
    with pytest.raises(ModelError, match="两次.*要写到海"):
        await ask(ctx, check=lambda result: [] if "海" in result.title else ["要写到海"])


@pytest.mark.parametrize("failure", [RuntimeError("请求超时"), {"success": False, "error": "余额不足"}, "  "])
async def test_every_failure_becomes_a_model_error(failure):
    with pytest.raises(ModelError):
        await ask(Scripted(failure))


@pytest.mark.parametrize(("route", "sent"), [
    ("planner", {"task_name": "planner"}),
    ("", {"task_name": "replyer"}),
    ("6.3-astra", {"task_name": "replyer", "model_name": "6.3-astra"}),
])
async def test_a_model_name_keeps_the_limits_of_the_steps_own_task(route, sent):
    ctx = Scripted('{"title": "好的"}')
    await ask(ctx, route=route)
    options = ctx.requests[0][1]
    assert {key: options[key] for key in ("task_name", "model_name") if key in options} == sent


async def test_time_limit_says_which_task_to_change():
    failure = {"success": False, "error": "任务 'x' 模型 'y' 触发硬超时 180.0s"}
    with pytest.raises(ModelError, match="点开「规划」，把「超时」调高"):
        await ask(Scripted(failure), route="planner")
    with pytest.raises(ModelError, match="点开「回复」"):
        await ask(Scripted(failure), route="6.3-astra")


def test_context_is_not_needed_until_a_call():
    HostModels(SimpleNamespace(), lambda step: step)
