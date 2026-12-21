from __future__ import annotations

import asyncio
import os
import stat
import time
from pathlib import Path

import pytest


def _write(path: Path, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"audio")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_cleanup_removes_only_expired_regular_files(plugin_import, tmp_path):
    module = plugin_import("core.temp_cleanup")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    now = 1_800_000_000.0
    cutoff = now - 72 * 3600
    expired = _write(temp_dir / "expired.mp3", cutoff - 1)
    boundary = _write(temp_dir / "boundary.mp3", cutoff)
    fresh = _write(temp_dir / "fresh.mp3", cutoff + 1)
    nested = _write(temp_dir / "nested" / "old.mp3", cutoff - 100)
    outside = _write(tmp_path / "outside.mp3", cutoff - 100)
    cleaner = module.TempFileCleaner(temp_dir, 72)

    removed = asyncio.run(cleaner.cleanup_once(now=now))

    assert cleaner.enabled
    assert removed == 2
    assert not expired.exists()
    assert not boundary.exists()
    assert fresh.exists()
    assert nested.exists()
    assert outside.exists()


def test_cleanup_skips_symlinks(plugin_import, tmp_path):
    module = plugin_import("core.temp_cleanup")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    target = _write(tmp_path / "outside.mp3", time.time() - 100 * 3600)
    link = temp_dir / "link.mp3"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("当前系统或权限不允许创建符号链接")
    cleaner = module.TempFileCleaner(temp_dir, 72)

    removed = asyncio.run(cleaner.cleanup_once())

    assert removed == 0
    assert link.is_symlink()
    assert target.exists()


def test_cleanup_skips_non_regular_entries(plugin_import, tmp_path, monkeypatch):
    module = plugin_import("core.temp_cleanup")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    link_like = _write(temp_dir / "link-like.mp3", time.time() - 100 * 3600)
    real_lstat = Path.lstat

    class FakeInfo:
        st_mode = stat.S_IFLNK
        st_mtime = 0.0

    def fake_lstat(self):
        if self == link_like:
            return FakeInfo()
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    cleaner = module.TempFileCleaner(temp_dir, 72)

    assert asyncio.run(cleaner.cleanup_once()) == 0
    assert link_like.exists()


def test_zero_ttl_disables_cleanup(plugin_import, tmp_path):
    module = plugin_import("core.temp_cleanup")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    now = time.time()
    old = _write(temp_dir / "old.mp3", now - 73 * 3600)
    cleaner = module.TempFileCleaner(temp_dir, 0)

    async def scenario():
        assert not cleaner.enabled
        assert await cleaner.cleanup_once(now=now) == 0
        assert await asyncio.wait_for(cleaner.run(), timeout=0.5) is None

    asyncio.run(scenario())
    assert old.exists()


def test_periodic_cleanup_runs_and_cancels(plugin_import, tmp_path):
    module = plugin_import("core.temp_cleanup")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    old = _write(temp_dir / "old.mp3", time.time() - 2 * 3600)
    cleaner = module.TempFileCleaner(temp_dir, 1, interval_seconds=0.01)

    async def scenario():
        task = asyncio.create_task(cleaner.run())
        for _ in range(100):
            if not old.exists():
                break
            await asyncio.sleep(0.01)
        assert not old.exists()
        task.cancel()
        results = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)

    asyncio.run(scenario())
