from __future__ import annotations

import asyncio
import contextvars

import pytest


def test_task_context_is_empty_and_name_is_applied(plugin_import):
    tasks_module = plugin_import("kira.tasks")

    async def scenario():
        manager = tasks_module.TaskManager()
        marker = contextvars.ContextVar("marker", default="default")
        marker.set("caller")
        seen = {}

        async def job():
            seen["marker"] = marker.get()
            return "done"

        task = manager.submit(job(), name="music_job")
        assert task.get_name() == "music_job"
        assert await task == "done"
        assert seen["marker"] == "default"
        await manager.cancel_all()
        assert await manager.cancel_all() is None

    asyncio.run(scenario())


def test_cancel_all_cancels_running_tasks(plugin_import):
    tasks_module = plugin_import("kira.tasks")

    async def scenario():
        manager = tasks_module.TaskManager()
        started = asyncio.Event()

        async def long_job():
            started.set()
            await asyncio.sleep(60)

        task = manager.submit(long_job(), name="long")
        await started.wait()
        await manager.cancel_all()
        assert task.cancelled()
        assert manager._tasks == set()

    asyncio.run(scenario())


def test_submit_after_close_closes_coroutine(plugin_import):
    tasks_module = plugin_import("kira.tasks")

    async def scenario():
        manager = tasks_module.TaskManager()
        await manager.cancel_all()
        coro = asyncio.sleep(0)
        with pytest.raises(RuntimeError, match="已关闭"):
            manager.submit(coro)
        assert coro.cr_frame is None

    asyncio.run(scenario())
