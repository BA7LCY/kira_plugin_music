from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from ..core.candidates import CandidateCache
from ..core.config import PluginConfig
from ..core.logging import logger
from .notifications import TASK_ACCEPTED_GUIDANCE, NotificationTarget

NotifyCallback = Callable[[NotificationTarget, str, dict[str, Any]], Awaitable[None]]

SEND_MODE_PRESETS: dict[str, tuple[str, ...]] = {
    "file": ("file_local", "file_link"),
    "voice": ("record_local", "record_link"),
    "link": ("text",),
    "file_local": ("file_local",),
    "file_link": ("file_link",),
    "record_local": ("record_local",),
    "record_link": ("record_link",),
    "text": ("text",),
    "card": ("card",),
    "文件": ("file_local", "file_link"),
    "语音": ("record_local", "record_link"),
    "链接": ("text",),
    "卡片": ("card",),
}


def _format_selected_song(song: Any, player: Any) -> str:
    """把已选歌曲整理成给主模型看的简短标签。"""
    raw_name = (song.name or "").strip()
    song_text = f"《{raw_name}》" if raw_name else "未知歌曲"
    artists = (song.artists or "").strip()
    if artists:
        song_text = f"{song_text} - {artists}"
    platform = getattr(player, "platform", None)
    source = (
        getattr(platform, "display_name", "") or getattr(platform, "name", "") or ""
    )
    source = str(source).strip() or "未知音源"
    return f"{song_text}（音源：{source}）"


class MusicActions:
    """LLM 工具背后的音乐动作，不导入 KiraAI 运行时。"""

    def __init__(
        self,
        *,
        config: PluginConfig,
        service: Any,
        sender: Any,
        candidates: CandidateCache,
        tasks: Any,
        notify: NotifyCallback,
    ) -> None:
        self.config = config
        self.service = service
        self.sender = sender
        self.candidates = candidates
        self.tasks = tasks
        self.notify = notify

    async def search_music(
        self,
        event: Any,
        song_name: str,
        artist: str = "",
        platform: str = "",
        show_candidates: bool = False,
    ) -> str:
        """搜索并缓存候选，返回给主模型的文字清单。"""
        query = (song_name or "").strip()
        if not query:
            return "请提供要搜索的歌名。"
        artist = (artist or "").strip()
        platform = (platform or "").strip()
        sid = getattr(event, "sid", "")
        if not sid:
            return "当前会话不可用，无法搜索歌曲。"
        try:
            result = await self.service.search_songs(
                query,
                artist=artist,
                platform=platform,
                limit=self.config.real_song_limit,
                fallback=not platform,
                require_match=True,
            )
        except ValueError:
            if platform:
                return (
                    f"音源「{platform}」不可用；指定音源时不会自动回退，"
                    "请换一个音源或去掉音源限制。"
                )
            return "当前没有可用的音乐源，请先在插件配置中启用至少一个音源。"
        if result.player is None or not result.songs:
            attempted = "、".join(result.attempted_sources) or "无"
            skipped = "、".join(getattr(result, "skipped_trial_sources", []) or [])
            skipped_text = (
                f"仅提供试听的音源已跳过：{skipped}；如需试听请明确指定音源。"
                if skipped
                else ""
            )
            artist_text = f"（{artist}）" if artist else ""
            return (
                f"未找到与《{query}》{artist_text}匹配的歌曲；"
                f"已尝试音源：{attempted}。{skipped_text}"
            )
        songs = result.songs
        enrich = getattr(self.service, "enrich_candidates", None)
        if callable(enrich):
            songs = await enrich(result.player, songs)
            result.songs = songs
        batch, reused = self.candidates.get_or_store(
            sid, result.player.platform.name, songs
        )
        text = self.sender.format_candidate_text(result.player, songs)
        notes: list[str] = []
        if reused:
            notes.append("候选与上次相同，已复用原候选批次。")
        skipped = "、".join(getattr(result, "skipped_trial_sources", []) or [])
        if skipped:
            notes.append(f"已跳过仅提供试听的音源：{skipped}。")
        if (
            show_candidates is True
            and "image" in self.config.search_config.select_modes
        ):
            if batch.image_sent:
                notes.append("候选图片已经发送过，本次不重复发送。")
            else:
                sent = await self.sender.send_candidate_image(
                    sid, event, result.player, songs
                )
                if sent:
                    batch.image_sent = True
                    notes.append("候选图片已发送。")
                else:
                    notes.append("候选图片发送失败，请直接使用下面的文字候选。")
        best = result.best_song
        best_line = ""
        if best is not None:
            best_line = f"\n最匹配：{best.name} - {best.artists or ''}"
        if getattr(best, "is_trial", False):
            notes.append("当前匹配只有试听片段，发送时会明确说明是试听。")
        note_text = ("\n" + "".join(notes)) if notes else ""
        return (
            f"{text}{best_line}{note_text}\n\n"
            f"候选批次：{batch.selection_id}（共 {len(songs)} 首）。"
            "点歌时若已明确匹配，直接调用 play_music；否则按需询问用户。"
            "用 candidate_index=编号 指定歌曲；若候选列表已更新，同时传 selection_id。"
            "用户要文件时，调用 play_music 并传 send_mode=file；要语音时传 voice，"
            "只要链接时传 link；在 QQ 平台上想要音乐卡片时传 card；"
            "不传则按插件配置的默认顺序发送。"
            "不要编造候选之外的歌曲。"
        )

    async def play_music(
        self,
        event: Any,
        song_name: str = "",
        artist: str = "",
        platform: str = "",
        candidate_index: int | str | None = None,
        selection_id: str = "",
        send_mode: str = "",
    ) -> str:
        """解析目标歌曲并提交后台发送，立即返回给主模型的受理提示。"""
        try:
            modes = self._resolve_send_modes(send_mode)
        except ValueError as exc:
            return str(exc)
        query = (song_name or "").strip()
        artist = (artist or "").strip()
        platform = (platform or "").strip()
        selection_id = (selection_id or "").strip()
        sid = getattr(event, "sid", "")
        if not sid:
            return "当前会话不可用，无法点歌。"
        target = NotificationTarget.from_event(event)
        if target is None:
            return "当前会话缺少适配器信息，无法点歌。"
        has_index = candidate_index not in (None, "")
        if has_index and query:
            return "candidate_index 和 song_name 只能提供一个。"
        player = None
        song = None
        if has_index:
            index = self._normalize_index(candidate_index)
            if index is None:
                return "候选编号必须是整数。"
            try:
                batch, song = self.candidates.resolve(sid, index, selection_id)
            except ValueError as exc:
                return str(exc)
            player = self.service.get_player(batch.player_name)
            if player is None:
                return f"候选对应的音源「{batch.player_name}」当前不可用，请重新搜索。"
        elif query:
            try:
                result = await self.service.search_songs(
                    query,
                    artist=artist,
                    platform=platform,
                    limit=self.config.real_song_limit,
                    fallback=not platform,
                    require_match=True,
                )
            except ValueError:
                if platform:
                    return f"音源「{platform}」不可用；指定音源时不会自动回退。"
                return "当前没有可用的音乐源，请先在插件配置中启用至少一个音源。"
            if result.player is None or result.best_song is None:
                attempted = "、".join(result.attempted_sources) or "无"
                artist_text = f"（{artist}）" if artist else ""
                return (
                    f"未找到与《{query}》{artist_text}可靠匹配的歌曲；"
                    f"已尝试音源：{attempted}。"
                )
            player = result.player
            song = result.best_song
        else:
            return "请提供 song_name 或 candidate_index。"
        if player is None or song is None:
            return "没有可播放的歌曲。"
        task_id = uuid.uuid4().hex[:12]
        self.tasks.submit(
            self._run_play(task_id, sid, target, player, song, modes),
            name=f"music_play_{task_id}",
        )
        return (
            f"请求已受理，任务编号：{task_id}。"
            f"已选歌曲：{_format_selected_song(song, player)}。"
            f"{TASK_ACCEPTED_GUIDANCE}"
        )

    @staticmethod
    def _resolve_send_modes(send_mode: str) -> list[str] | None:
        """将发送方式别名展开为发送层使用的模式列表；为空时返回 None。"""
        mode = str(send_mode or "").strip().lower()
        if not mode:
            return None
        preset = SEND_MODE_PRESETS.get(mode)
        if preset is None:
            raise ValueError(
                f"不支持的发送方式：{mode}；可用：file（文件）、voice（语音）、link（链接）、"
                "card（QQ 音乐卡片），或 file_local、file_link、record_local、record_link、text。"
            )
        return list(preset)

    @staticmethod
    def _normalize_index(value: int | str | None) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            text = value.strip()
            if not text or not text.lstrip("+-").isdigit():
                return None
            try:
                return int(text)
            except ValueError:
                return None
        return None

    async def _run_play(
        self,
        task_id: str,
        sid: str,
        target: NotificationTarget,
        player: Any,
        song: Any,
        modes: list[str] | None = None,
    ) -> None:
        try:
            sent, _, error = await self.sender.send_song_detailed(
                sid, target, player, song, modes=modes
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception(f"点歌任务 {task_id} 发送异常")
            await self._notify_failure(
                target, task_id, player, song, str(exc) or "发送异常"
            )
            return
        if sent:
            logger.debug(f"点歌任务 {task_id} 发送成功")
            return
        await self._notify_failure(
            target, task_id, player, song, error or "所有发送方式都失败"
        )

    async def _notify_failure(
        self,
        target: NotificationTarget,
        task_id: str,
        player: Any,
        song: Any,
        error: str,
    ) -> None:
        facts = {
            "task_id": task_id,
            "status": "failed",
            "action": "play",
            "platform": player.platform.display_name,
            "song": song.name or "",
            "artists": song.artists or "",
            "error": error,
        }
        try:
            await self.notify(target, task_id, facts)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"点歌任务 {task_id} 发布失败通知异常：{exc}")

    async def get_lyrics(
        self,
        event: Any,
        song_name: str,
        artist: str = "",
        platform: str = "",
    ) -> str:
        """查找歌词并把歌词正文交给主模型。"""
        del event
        query = (song_name or "").strip()
        if not query:
            return "请提供要查询歌词的歌名。"
        artist = (artist or "").strip()
        platform = (platform or "").strip()
        try:
            result = await self.service.find_lyrics(
                query,
                artist=artist,
                platform=platform,
                fallback=not platform,
            )
        except ValueError:
            if platform:
                return f"音源「{platform}」不可用；指定音源时不会自动回退。"
            return "当前没有可用的音乐源，请先在插件配置中启用至少一个音源。"
        song = result.best_song
        if song is None or not song.lyrics:
            attempted = "、".join(result.attempted_sources) or "无"
            return f"未找到《{query}》的匹配歌词；已尝试音源：{attempted}。"
        source = result.player.platform.display_name if result.player else "未知"
        return (
            f"音源：{source}\n"
            f"歌曲：{song.name or ''}\n"
            f"作者：{song.artists or ''}\n"
            f"歌词：\n{song.lyrics}"
        )

    def get_listening_room(self) -> str:
        """返回配置好的听歌房链接。"""
        url = (self.config.listening_room_url or "").strip()
        if not url:
            return "没有配置听歌房链接。"
        return f"听歌房链接：{url}"
