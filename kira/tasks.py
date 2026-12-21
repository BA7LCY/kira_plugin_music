from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Coroutine
from typing import Any

from ..core.logging import logger


class TaskManager:
    """管理插件后台任务，任务使用独立的空 ContextVar 上下文。"""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

    def submit(
        self,
        coro: Coroutine[Any, Any, Any],
        *,
        name: str | None = None,
    ) -> asyncio.Task[Any]:
        """提交后台任务，不继承调用方回复轮次的 ContextVar。"""
        if self._closed:
            coro.close()
            raise RuntimeError("音乐插件后台任务管理器已关闭")
        loop = asyncio.get_running_loop()
        # Python 3.10 不支持 loop.create_task 的 context 参数，
        # 先在空 Context 中创建任务，再单独设置名称。
        task = contextvars.Context().run(loop.create_task, coro)
        if name:
            task.set_name(name)
        self._tasks.add(task)
        task.add_done_callback(self._on_done)
        return task

    def _on_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(f"音乐插件后台任务异常：{exc!r}")

    async def cancel_all(self) -> None:
        """取消全部后台任务并等待收尾，可重复调用。"""
        self._closed = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
