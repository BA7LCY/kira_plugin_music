from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

from .model import Song


@dataclass(slots=True)
class CandidateBatch:
    """候选歌曲批次，只在插件内存中短暂保存。"""

    selection_id: str
    player_name: str
    songs: list[Song]
    created_at: float
    expires_at: float
    image_sent: bool = False


class CandidateCache:
    """按会话保存最近一次搜索的候选歌曲，不落盘。"""

    def __init__(self, ttl_seconds: float = 1800.0, max_sessions: int = 64):
        self._ttl = max(1.0, float(ttl_seconds))
        self._max_sessions = max(1, int(max_sessions))
        self._items: OrderedDict[str, CandidateBatch] = OrderedDict()

    def _purge_expired(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        expired = [
            sid for sid, batch in self._items.items() if batch.expires_at <= current
        ]
        for sid in expired:
            self._items.pop(sid, None)

    def store(self, sid: str, player_name: str, songs: list[Song]) -> CandidateBatch:
        """保存一批候选，并返回带编号的批次信息。"""
        if not songs:
            raise ValueError("候选歌曲不能为空")
        now = time.monotonic()
        self._purge_expired(now)
        batch = CandidateBatch(
            selection_id=uuid.uuid4().hex[:12],
            player_name=player_name,
            songs=list(songs),
            created_at=now,
            expires_at=now + self._ttl,
        )
        self._items.pop(sid, None)
        self._items[sid] = batch
        while len(self._items) > self._max_sessions:
            self._items.popitem(last=False)
        return batch

    @staticmethod
    def _song_fingerprint(songs: list[Song]) -> tuple:
        """Return identity fields that make two candidate lists equivalent."""
        return tuple(
            (
                song.id,
                song.source,
                song.name,
                song.artists,
                song.duration,
                song.cover_url,
            )
            for song in songs
        )

    def get_or_store(
        self, sid: str, player_name: str, songs: list[Song]
    ) -> tuple[CandidateBatch, bool]:
        """Reuse an equivalent candidate batch, otherwise store a new one.

        Args:
            sid: Session identifier.
            player_name: Source that produced the candidates.
            songs: Candidate songs in display order.

        Returns:
            The active batch and whether it was reused. Reusing a batch keeps
            its selection ID and image-sent state so repeated searches do not
            invalidate the previous selection or resend the candidate image.
        """
        if not songs:
            raise ValueError("候选歌曲不能为空")
        now = time.monotonic()
        self._purge_expired(now)
        current = self._items.get(sid)
        if (
            current is not None
            and current.player_name == player_name
            and self._song_fingerprint(current.songs) == self._song_fingerprint(songs)
        ):
            current.songs = list(songs)
            current.expires_at = now + self._ttl
            self._items.move_to_end(sid)
            return current, True
        return self.store(sid, player_name, songs), False

    def get(self, sid: str) -> CandidateBatch | None:
        """读取会话当前候选；过期后自动清理。"""
        self._purge_expired()
        return self._items.get(sid)

    def resolve(
        self, sid: str, index: int, selection_id: str = ""
    ) -> tuple[CandidateBatch, Song]:
        """按候选编号取出歌曲，并校验批次是否仍有效。"""
        batch = self.get(sid)
        if batch is None:
            raise ValueError("没有可用的候选歌曲，请先搜索歌曲。")
        if selection_id and selection_id != batch.selection_id:
            raise ValueError("候选列表已更新，请使用最新搜索结果中的编号。")
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError("候选编号必须是整数。")
        if index < 1 or index > len(batch.songs):
            raise ValueError(f"候选编号超出范围，当前有 {len(batch.songs)} 首候选。")
        return batch, batch.songs[index - 1]

    def clear(self, sid: str) -> None:
        self._items.pop(sid, None)

    def clear_all(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)
