"""唯一的模型调用入口：要求 JSON、按模型校验、把具体问题退回去重写一次。"""

from typing import Any, Callable, Dict, List, Literal, Optional, Protocol, Type, TypeVar

import json
import logging
import re

from json_repair import repair_json
from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)
Step = Literal["builder", "planner", "interpreter", "weaver", "compactor"]
Check = Callable[[Any], List[str]]

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")

# 一次回答该等多久由 MaiBot 的“硬超时”决定，用户可以为慢模型调高；这里只防止连接断了还永远等下去。
_TIMEOUT_MS = 30 * 60_000
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_THINK = re.compile(r"<think>.*?</think>", re.S)


# 每一步沿用哪个 MaiBot 任务的参数与时限。设置里填的是具体模型时也用它，
# 否则 MaiBot 会改用“工具”任务的时限，在“回复”里调高超时便不起作用。
_HOME_TASK: Dict[str, str] = {
    "builder": "replyer", "planner": "planner", "interpreter": "replyer", "weaver": "replyer", "compactor": "utils"}
_TASK_LABELS = {"replyer": "回复", "planner": "规划", "utils": "工具", "memory": "记忆", "learner": "学习", "fast_model": "快速", "vlm": "识图"}


class ModelError(RuntimeError):
    """模型没有给出可用的结果。"""


class Models(Protocol):
    async def structured(self, step: Step, system: str, user: str, shape: Type[M], *,
                         check: Optional[Check] = None, temperature: Optional[float] = None) -> M: ...


def parse_json(text: str) -> Dict[str, Any]:
    body = _THINK.sub("", text).strip()
    fenced = _FENCE.search(body)
    if fenced:
        body = fenced.group(1).strip()
    start = body.find("{")
    if start < 0:
        raise ValueError("回复里没有 JSON 对象")
    body = body[start:]
    try:
        value, _end = json.JSONDecoder().raw_decode(body)
    except json.JSONDecodeError:
        # 中文模型常在正文里漏转义引号，只在严格解析失败后才修复。
        value = repair_json(body, return_objects=True, ensure_ascii=False)
    if not isinstance(value, dict) or not value:
        raise ValueError("回复不是有效的 JSON 对象")
    return value


def describe(error: ValidationError) -> List[str]:
    return [f"{'.'.join(str(part) for part in item['loc']) or '整体'}：{item['msg']}" for item in error.errors()[:12]]


class HostModels:
    """通过 MaiBot 已配置的模型生成。"""

    def __init__(self, ctx: Any, route: Callable[[Step], str]) -> None:
        self._ctx = ctx
        self._route = route
        self._tasks: List[str] = []

    async def _target(self, step: Step) -> Dict[str, str]:
        """设置里填的可能是任务名，也可能是具体模型名。"""
        if not self._tasks:
            self._tasks = await self._ctx.llm.get_available_models()
        name = self._route(step).strip()
        if not name or name in self._tasks:
            return {"task_name": name or _HOME_TASK[step]}
        return {"task_name": _HOME_TASK[step], "model_name": name}

    async def structured(self, step: Step, system: str, user: str, shape: Type[M], *,
                         check: Optional[Check] = None, temperature: Optional[float] = None) -> M:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        problems: List[str] = []
        for _attempt in range(2):
            text = await self._generate(step, messages, temperature)
            try:
                result = shape.model_validate(parse_json(text))
                problems = check(result) if check is not None else []
            except ValidationError as error:
                problems = describe(error)
            except ValueError as error:
                problems = [str(error)]
            else:
                if not problems:
                    return result
            messages = [
                *messages[:2],
                {"role": "assistant", "content": text},
                {"role": "user", "content": "上面的结果有这些问题：\n- " + "\n- ".join(problems)
                    + "\n请改正后重新输出完整的 JSON，只输出 JSON。"},
            ]
            logger.info("%s 的结果需要重写：%s", step, "；".join(problems))
        raise ModelError(f"{step} 两次都没有给出合格的结果：{'；'.join(problems)}")

    async def _generate(self, step: Step, messages: List[Dict[str, str]], temperature: Optional[float]) -> str:
        try:
            target = await self._target(step)
            result = await self._ctx.llm.generate(
                prompt=messages, temperature=temperature, timeout_ms=_TIMEOUT_MS, **target)
        except Exception as error:
            # 超时、断线等传输错误与“模型没答好”同样处理：由调用方决定重试还是照草稿过。
            raise ModelError(f"{step} 没能调用模型：{error or type(error).__name__}") from error
        if not result.get("success"):
            reason = str(result.get("error") or result.get("response") or "未知原因")
            if "硬超时" in reason:
                task = _TASK_LABELS.get(target["task_name"], target["task_name"])
                reason += f"。这是 MaiBot 给「{task}」任务设的时限：在模型配置的「分工」里点开「{task}」，把「超时」调高后再试"
            raise ModelError(f"{step} 调用模型失败：{reason}")
        text = str(result.get("response") or "")
        if not text.strip():
            raise ModelError(f"{step} 返回了空内容")
        return text
