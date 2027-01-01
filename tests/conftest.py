"""按 MaiBot Runner 的方式加载插件包，并提供假时钟、假模型与假宿主。"""

from datetime import datetime, timedelta
from pathlib import Path
from random import Random
from typing import Any, Callable, Dict, List
from zoneinfo import ZoneInfo

import importlib.util
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "personae_plugin"

if PACKAGE not in sys.modules:
    spec = importlib.util.spec_from_file_location(PACKAGE, ROOT / "plugin.py", submodule_search_locations=[str(ROOT)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)

from personae_plugin.personae.life.clock import LifeClock  # noqa: E402
from personae_plugin.personae.life.plans import Plans  # noqa: E402
from personae_plugin.personae.models import Dossier, Friend, Persona, YearRecord  # noqa: E402
from personae_plugin.personae.store import Store  # noqa: E402
from personae_plugin.settings import PersonaeConfig  # noqa: E402

ZONE = ZoneInfo("Asia/Shanghai")


class Hand:
    """可以拨动的时钟。"""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def set(self, text: str) -> None:
        self.now = datetime.fromisoformat(text).replace(tzinfo=ZONE)

    def forward(self, **delta: int) -> None:
        self.now += timedelta(**delta)


class FakeModels:
    """按步骤登记应答函数；记录每次的提示词，并执行真实的校验。"""

    def __init__(self) -> None:
        self.answers: Dict[str, Callable[[str, str], Dict[str, Any]]] = {}
        self.calls: List[Dict[str, str]] = []

    async def structured(self, step: str, system: str, user: str, shape: Any, *, check: Any = None,
                         temperature: Any = None) -> Any:
        from personae_plugin.personae.llm import ModelError, describe
        from pydantic import ValidationError

        self.calls.append({"step": step, "shape": shape.__name__, "system": system, "user": user})
        answer = self.answers.get(shape.__name__)
        if answer is None:
            raise ModelError(f"没有为 {shape.__name__} 准备应答")
        try:
            result = shape.model_validate(answer(system, user))
        except ValidationError as error:
            raise ModelError("；".join(describe(error))) from error
        problems = check(result) if check else []
        if problems:
            raise ModelError("；".join(problems))
        return result

    def of(self, shape: str) -> List[Dict[str, str]]:
        return [call for call in self.calls if call["shape"] == shape]


class FakeHost:
    """记录插件对宿主的调用。"""

    def __init__(self) -> None:
        self.rules: Dict[str, Any] = {}
        self.triggers: List[Dict[str, Any]] = []
        self.images: List[Any] = []
        self.drawn: List[Dict[str, Any]] = []
        self.streams = [
            {"session_id": "private-1", "chat_type": "private"}, {"session_id": "group-1", "chat_type": "group"}]
        self.messages: Dict[str, List[Dict[str, Any]]] = {}
        self.chat = self.tool = self.message = self.maisaka = self.proactive = self.send = self

    async def get_all_streams(self, platform: str) -> List[Dict[str, Any]]:
        assert platform == "all_platforms"
        return self.streams

    async def set_builtin_tool_block_rule(self, rule_id: str, *, scope: Any, tool_names: List[str]) -> None:
        assert tool_names == ["reply"]
        self.rules[rule_id] = scope

    async def remove_builtin_tool_block_rule(self, rule_id: str) -> None:
        del self.rules[rule_id]

    async def get_by_time_in_chat(self, chat_id: str, start_time: str, end_time: str, **options: Any) -> List[Dict[str, Any]]:
        found = [item for item in self.messages.get(chat_id, [])
                 if float(start_time) <= item["at"] <= float(end_time)
                 and not (options.get("filter_mai") and item.get("mine"))]
        return found[-options["limit"]:] if options.get("limit") else found

    def say(self, chat_id: str, at: datetime, text: str, *, mine: bool = False, **extra: Any) -> None:
        """聊天里多了一条消息。"""
        rows = self.messages.setdefault(chat_id, [])
        rows.append({"at": at.timestamp(), "timestamp": str(at.timestamp()), "mine": mine, "message_id": f"{chat_id}:{len(rows)}",
                     "processed_plain_text": text, "message_info": {"user_info": {"user_nickname": "阿明"}}, **extra})

    async def trigger(self, stream_id: str, intent: str, **options: Any) -> Dict[str, Any]:
        self.triggers.append({"stream_id": stream_id, "intent": intent, **options})
        return {"success": True}

    async def call_capability(self, capability: str, timeout_ms: int = 0, **args: Any) -> Dict[str, Any]:
        """麦麦绘卷的替身，给出一张真的 PNG。"""
        from base64 import b64encode
        from io import BytesIO

        from PIL import Image

        assert capability == "api.call" and args["api_name"] == "1021143806.mais_art_journal.generate_image"
        self.drawn.append(args["args"])
        buffer = BytesIO()
        Image.new("RGB", (640, 480), "teal").save(buffer, "PNG")
        return {"success": True, "image_base64": b64encode(buffer.getvalue()).decode("ascii")}

    async def image(self, data: str, stream_id: str) -> bool:
        self.images.append((stream_id, data))
        return True


@pytest.fixture
def hand() -> Hand:
    return Hand(datetime(2026, 12, 28, 5, 30, tzinfo=ZONE))


@pytest.fixture
def clock(hand: Hand) -> LifeClock:
    return LifeClock("Asia/Shanghai", "05:30", hand)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    opened = Store(tmp_path / "personae.db")
    yield opened
    opened.close()


@pytest.fixture
def config() -> PersonaeConfig:
    return PersonaeConfig()


@pytest.fixture
def rng() -> Random:
    return Random(7)


@pytest.fixture
def persona(store: Store, hand: Hand) -> Persona:
    """一个写好了履历的角色，带三位朋友：同城、网友、外地。"""
    dossier = Dossier(name="林见夏", gender="女", birth_date="2004-05-17", hometown="泉州", city="杭州",
                      occupation="大三，读城市规划", nature="慢热，好奇心重", temperament="嘴硬心软", taboos="医院")
    person = store.put(Persona(label="林见夏", created_at=hand(), status="ready", dossier=dossier, dossier_approved=True))
    friends = [
        ("near", "周渡", "杭州", False, "both"), ("net", "阿鳐", "哈尔滨", True, "online"), ("far", "苏苓", "成都", True, "both")]
    for key, name, city, travel, channel in friends:
        store.put(Friend(id=f"friend_{key}", persona_id=person.id, name=name, met_year=2020, how_met=f"和{name}在天台相识",
                         getting_along="互相损", closeness=60, city=city, needs_travel=travel, channel=channel,
                         speech="说话带刺", appearance="短发"))
    store.put(YearRecord(persona_id=person.id, start_year=2020, end_year=2020, age_label="16 岁", title="天台那年",
                         summary="高一，常去学校天台看海。", moments=[
                             {"when": "秋天", "did": "在天台捡到一把口琴", "underwent": "被值日老师没收", "people": ["周渡"]}]))
    store.put(YearRecord(persona_id=person.id, start_year=2026, end_year=2026, age_label="22 岁", title="图纸堆里的一年",
                         summary="忙着做课程设计。", moments=[{"when": "三月", "did": "通宵画图"}]))
    store.activate(person.id)
    return person


@pytest.fixture
def plans(store: Store) -> Plans:
    return Plans(store)
