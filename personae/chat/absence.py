"""真的不在：忙的时候禁用 MaiBot 的 reply 工具，回来再看未读。

``reply`` 工具由宿主的禁用规则拦下；被动式回复模式没有这个工具，由 Replyer Hook 中止，两处判断同源。
"""

from datetime import datetime, timedelta
from random import Random, SystemRandom
from typing import Any, Callable, Dict, List, Optional

import logging

from ..models import Block
from .streams import Streams

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")

_RULE = "personae-away"
_GLANCE_CLOSED = (10, 35)
_GLANCE_OPEN = (4, 9)
_CAP_OPEN = 6


class Absence:
    def __init__(self, ctx: Any, streams: Streams, settings: Callable[[], Any], rng: Optional[Random] = None) -> None:
        self._ctx = ctx
        self._streams = streams
        self._settings = settings
        self._rng = rng or SystemRandom()
        self._rules: Dict[str, Any] = {}
        self._unread: Dict[str, datetime] = {}
        self._block_id = ""
        self._open_until: Optional[datetime] = None
        self._next_open: Optional[datetime] = None
        self.closed = False
        self.closed_since: Optional[datetime] = None

    # ------------------------------------------------ 该不该看手机

    def _minutes(self, span: tuple) -> timedelta:
        return timedelta(minutes=self._rng.randint(*span))

    def _wants_closed(self, now: datetime, block: Optional[Block]) -> bool:
        settings = self._settings().absence
        if settings.mode == "soft" or block is None or block.attention == "free":
            self._open_until = self._next_open = None
            return False
        if block.kind == "sleep":
            self._open_until = self._next_open = None
            return settings.sleep_silent
        cap = timedelta(minutes=settings.max_silence_minutes)
        if block.id != self._block_id:
            # 换了一段新安排，重新估计下一次看手机的时间。
            self._open_until = None
            self._next_open = None
        if self._open_until is not None:
            if now < self._open_until:
                return False
            self._open_until = self._next_open = None
        if self._next_open is None:
            wait = min(self._minutes(_GLANCE_CLOSED), cap) if block.attention == "glance" else cap
            self._next_open = now + wait
            return True
        if now >= self._next_open:
            self._open_until = now + (self._minutes(_GLANCE_OPEN) if block.attention == "glance"
                                      else timedelta(minutes=_CAP_OPEN))
            return False
        return True

    async def update(self, now: datetime, block: Optional[Block]) -> None:
        wants_closed = self._wants_closed(now, block)
        self._block_id = block.id if block is not None else ""
        if wants_closed:
            await self._apply_rules()
            if not self.closed:
                self.closed, self.closed_since = True, now
        elif self.closed or self._rules:
            await self.release(now)

    async def release(self, now: Optional[datetime] = None) -> None:
        """回到能回消息的状态，并去看这段时间的未读。"""
        for rule_id in list(self._rules):
            await self._ctx.tool.remove_builtin_tool_block_rule(rule_id)
            self._rules.pop(rule_id)
        self.closed, self.closed_since = False, None
        unread, self._unread = self._unread, {}
        if now is not None:
            for session_id, since in unread.items():
                await self._look_at(session_id, since, now)

    # ------------------------------------------------ 拦截

    async def _wanted_rules(self) -> Dict[str, Any]:
        settings = self._settings()
        excluded = settings.chat.excluded_stream_ids
        scope = settings.absence.scope
        if not excluded:
            return {_RULE: "global" if scope == "all" else {"chat_type": scope}}
        # 宿主的规则只能写“对谁生效”，有排除名单时改为逐个聊天设置。
        streams = await self._streams.refresh()
        return {f"{_RULE}:{item['session_id']}": {"session_id": item["session_id"]} for item in streams
                if item["session_id"] not in excluded and scope in ("all", item["chat_type"])}

    async def _apply_rules(self) -> None:
        wanted = await self._wanted_rules()
        for rule_id in [item for item in self._rules if item not in wanted]:
            await self._ctx.tool.remove_builtin_tool_block_rule(rule_id)
            self._rules.pop(rule_id)
        for rule_id, scope in wanted.items():
            if self._rules.get(rule_id) != scope:
                await self._ctx.tool.set_builtin_tool_block_rule(rule_id, scope=scope, tool_names=["reply"])
                self._rules[rule_id] = scope

    async def covers(self, session_id: str) -> bool:
        """此刻是否不该在这个聊天里回复。"""
        if not self.closed or self._streams.excluded(session_id):
            return False
        scope = self._settings().absence.scope
        return scope == "all" or await self._streams.chat_type(session_id) == scope

    def note_unread(self, session_id: str, now: datetime) -> None:
        self._unread.setdefault(session_id, now)

    def forget_unread(self, session_id: str) -> None:
        """这个聊天正在当场处理，回来后不必再看一遍。"""
        self._unread.pop(session_id, None)

    # ------------------------------------------------ 回来以后

    async def _look_at(self, session_id: str, since: datetime, now: datetime) -> None:
        messages: List[Dict[str, Any]] = await self._ctx.message.get_by_time_in_chat(
            session_id, str(since.timestamp() - 60), str(now.timestamp()), filter_mai=True, filter_command=True) or []
        if await self._streams.chat_type(session_id) == "group":
            # 群里没被点名的闲聊，错过就错过了。
            messages = [item for item in messages if item.get("is_mentioned") or item.get("is_at")]
        if not messages:
            return
        minutes = max(1, round((now - since).total_seconds() / 60))
        result = await self._ctx.maisaka.proactive.trigger(
            stream_id=session_id,
            intent=(f"你刚才一直没看手机，现在才看到大约 {minutes} 分钟前开始的 {len(messages)} 条未读消息。"
                    "按你的性子决定：回哪一句、怎么回，还是先放着。不必道歉连连，也不必逐条补回；"
                    "如果话题已经过去了，可以不提。"),
            reason="忙完看手机")
        if not result.get("success"):
            logger.warning("回看未读没有送达 %s：%s", session_id, result.get("error"))
