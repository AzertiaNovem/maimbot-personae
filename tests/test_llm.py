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

    async def generate(self, prompt, **options):
        self.requests.append((prompt, options))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"success": True, "response": reply} if isinstance(reply, str) else reply


def ask(ctx, **options):
    return HostModels(ctx, lambda step: f"task-{step}").structured("weaver", "系统", "用户", Shape, **options)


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
    assert ctx.requests[0][1]["model"] == "task-weaver" and ctx.requests[0][1]["timeout_ms"] >= 30 * 60_000, "不能比用户在 MaiBot 里调高的硬超时更早放弃"


async def test_custom_check_and_giving_up():
    ctx = Scripted('{"title": "不合适"}', '{"title": "还是不合适"}')
    with pytest.raises(ModelError, match="两次.*要写到海"):
        await ask(ctx, check=lambda result: [] if "海" in result.title else ["要写到海"])


@pytest.mark.parametrize("failure", [RuntimeError("请求超时"), {"success": False, "error": "余额不足"}, "  "])
async def test_every_failure_becomes_a_model_error(failure):
    with pytest.raises(ModelError):
        await ask(Scripted(failure))


def test_context_is_not_needed_until_a_call():
    HostModels(SimpleNamespace(), lambda step: step)
