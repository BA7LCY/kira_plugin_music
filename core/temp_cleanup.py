"""按保留时间清理插件临时音频文件。

临时音频位于插件数据目录的 temp 子目录。清理器只处理该目录根下的普通文件，
不跟随符号链接，不递归子目录，也不触碰数据库、配置和登录凭据。
"""

from __future__ import annotations

import asyncio
import stat
import time
from pathlib import Path

from .logging import logger

MAX_TTL_HOURS = 8760
CLEANUP_INTERVAL_SECONDS = 3600.0


class TempFileCleaner:
    """按保留时间清理 temp 目录中下载的临时音频。"""

    def __init__(
        self,
        temp_dir: Path,
        ttl_hours: int,
        interval_seconds: float = CLEANUP_INTERVAL_SECONDS,
    ) -> None:
        self.temp_dir = Path(temp_dir)
        self.ttl_hours = min(max(0, int(ttl_hours)), MAX_TTL_HOURS)
        self.interval_seconds = max(0.01, float(interval_seconds))

    @property
    def enabled(self) -> bool:
        """保留时长大于 0 时才启用清理。"""
        return self.ttl_hours > 0

    async def run(self) -> None:
        """按固定间隔清理过期音频，可由宿主取消。"""
        if not self.enabled:
            return
        while True:
            await asyncio.sleep(self.interval_seconds)
            await self.cleanup_once()

    async def cleanup_once(self, *, now: float | None = None) -> int:
        """清理一次过期音频，返回删除的文件数量。"""
        if not self.enabled:
            return 0
        try:
            removed = await asyncio.to_thread(self._cleanup_sync, now)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"清理临时音频文件失败：{exc}")
            return 0
        if removed:
            logger.info(f"已清理 {removed} 个过期临时音频文件")
        return removed

    def _cleanup_sync(self, now: float | None) -> int:
        cutoff = (time.time() if now is None else now) - self.ttl_hours * 3600
        try:
            entries = list(self.temp_dir.iterdir()) if self.temp_dir.is_dir() else []
        except OSError as exc:
            logger.warning(f"读取临时音频目录失败：{exc}")
            return 0
        removed = 0
        for entry in entries:
            try:
                info = entry.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                if info.st_mtime > cutoff:
                    continue
                entry.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning(f"删除过期临时音频失败（{entry.name}）：{exc}")
                continue
            removed += 1
        return removed
