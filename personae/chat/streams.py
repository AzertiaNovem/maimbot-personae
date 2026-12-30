"""聊天流信息的缓存，以及“本插件管不管这个聊天”的唯一判断处。"""

from typing import Any, Callable, Dict, List, Optional


class Streams:
    def __init__(self, ctx: Any, settings: Callable[[], Any]) -> None:
        self._ctx = ctx
        self._settings = settings
        self._known: Dict[str, Dict[str, Any]] = {}

    async def refresh(self) -> List[Dict[str, Any]]:
        streams = await self._ctx.chat.get_all_streams("all_platforms")
        self._known = {item["session_id"]: item for item in streams or [] if item.get("session_id")}
        return list(self._known.values())

    async def chat_type(self, session_id: str) -> Optional[str]:
        if session_id not in self._known:
            await self.refresh()
        found = self._known.get(session_id)
        return found["chat_type"] if found else None

    def excluded(self, session_id: str) -> bool:
        return session_id in self._settings().chat.excluded_stream_ids
