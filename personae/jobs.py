"""后台任务。页面接口限时 10 秒，写履历要十几分钟，因此只返回进度，由页面轮询。"""

from typing import Any, Awaitable, Callable, Dict, List, Optional

import asyncio
import logging

from .store import Store

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")


class Progress:
    """任务体用它汇报进度，每次汇报都会落库，重启后仍能看到停在哪里。"""

    def __init__(self, store: Store, persona_id: str, kind: str, title: str) -> None:
        self._store = store
        self._persona_id = persona_id
        self.state: Dict[str, Any] = {
            "kind": kind, "title": title, "status": "running", "stage": "准备中", "done": 0, "total": 0, "error": "",
        }
        self.save()

    def save(self) -> None:
        self._store.set_fact(self._persona_id, "job", self.state)

    def report(self, stage: str, done: Optional[int] = None, total: Optional[int] = None) -> None:
        self.state["stage"] = stage
        if done is not None:
            self.state["done"] = done
        if total is not None:
            self.state["total"] = total
        self.save()

    def finish(self, status: str, error: str = "") -> None:
        self.state.update(status=status, error=error)
        self.save()


Body = Callable[[Progress], Awaitable[None]]


class Jobs:
    """每个角色同一时间只跑一个任务。"""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._running: Dict[str, "asyncio.Task[None]"] = {}
        for persona in store.personas():
            job = store.fact(persona.id, "job")
            if job and job["status"] == "running":
                job["status"] = "interrupted"
                store.set_fact(persona.id, "job", job)

    def busy(self, persona_id: str) -> bool:
        task = self._running.get(persona_id)
        return task is not None and not task.done()

    def start(self, persona_id: str, kind: str, title: str, body: Body) -> Dict[str, Any]:
        if self.busy(persona_id):
            raise RuntimeError("这个角色还有任务在进行，请等它完成或先停止")
        progress = Progress(self._store, persona_id, kind, title)
        self._running[persona_id] = asyncio.create_task(self._run(progress, body), name=f"personae:{kind}")
        return progress.state

    async def _run(self, progress: Progress, body: Body) -> None:
        try:
            await body(progress)
        except asyncio.CancelledError:
            progress.finish("cancelled")
            raise
        except Exception as error:
            logger.error("%s 失败：%s", progress.state["title"], error, exc_info=True)
            progress.finish("failed", str(error))
        else:
            progress.finish("done")

    def status(self, persona_id: str) -> Optional[Dict[str, Any]]:
        return self._store.fact(persona_id, "job")

    async def cancel(self, persona_id: str) -> None:
        task = self._running.get(persona_id)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def wait(self, persona_id: str) -> None:
        task = self._running.get(persona_id)
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        """插件卸载：标记为 interrupted，下次可以接着写。"""
        tasks: List["asyncio.Task[None]"] = [task for task in self._running.values() if not task.done()]
        running = [persona_id for persona_id, task in self._running.items() if not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for persona_id in running:
            job = self._store.fact(persona_id, "job")
            if job is not None:
                job["status"] = "interrupted"
                self._store.set_fact(persona_id, "job", job)
