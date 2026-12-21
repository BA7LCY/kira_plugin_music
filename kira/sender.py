from __future__ import annotations

import asyncio
import base64
import random
import re
from io import BytesIO
from pathlib import Path
from typing import Any

from core.chat import KiraIMSentResult, KiraMessageBatchEvent, MessageChain
from core.chat.message_elements import File, Image, Record, Text
from PIL import Image as PILImage

from ..core.config import PluginConfig
from ..core.logging import logger
from ..core.lyrics_renderer import LyricsRenderer
from ..core.model import Song
from ..core.platform.base import BaseMusicPlayer
from ..core.song_renderer import CardRenderer
from ..core.utils import clean_comment_text, format_duration

_COVER_CONCURRENCY = 5
_INVALID_FILE_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]+')
TRIAL_NOTICE = "当前音源仅提供试听片段，并非完整版。"
_CARD_SOURCES: dict[str, tuple[str, str]] = {
    "qqmusic": ("qq", "note"),
    "xunhuisi": ("qq", "id"),
    "netease": ("163", "id"),
    "netease_api": ("163", "id"),
    "kugou": ("kugou", "id"),
    "kugou_api": ("kugou", "id"),
    "kuwo": ("kuwo", "id"),
}


class MusicSender:
    """把歌曲、候选图、评论和歌词发送到 KiraAI 当前会话。"""

    def __init__(
        self,
        ctx: Any,
        config: PluginConfig,
        music_service: Any,
        lyrics_renderer: LyricsRenderer,
        song_renderer: CardRenderer,
    ):
        self.ctx = ctx
        self.cfg = config
        self.music_service = music_service
        self.lyrics_renderer = lyrics_renderer
        self.song_renderer = song_renderer
        self._cover_slots = asyncio.Semaphore(_COVER_CONCURRENCY)

    async def close(self) -> None:
        """当前没有需要关闭的后台资源，保留可重入接口。"""

    @staticmethod
    def _supports(event: KiraMessageBatchEvent | None, element: str) -> bool:
        """按适配器声明的消息元素能力判断是否可发。"""
        if event is None:
            return True
        supported = getattr(event, "supported_elements", None)
        if not supported:
            return True
        return element in supported

    async def _send(self, sid: str, elements: list[Any]) -> KiraIMSentResult:
        """统一走 KiraAI 发送历史，失败时只记录日志。"""
        try:
            result = await self.ctx.send_message_chain(sid, MessageChain(elements))
        except Exception as exc:
            logger.warning(f"发送音乐消息失败：{exc}")
            return KiraIMSentResult(ok=False, err=str(exc))
        if not result.ok:
            logger.warning(f"发送音乐消息被拒绝：{result.err}")
        return result

    @staticmethod
    def _card_payload(song: Song) -> tuple[str, str] | None:
        """Return the OneBot music card type and provider-specific ID."""
        source = str(getattr(song, "source", "") or "").strip()
        spec = _CARD_SOURCES.get(source)
        if spec is None:
            return None
        card_type, id_field = spec
        declared_type = getattr(song, "card_type", None)
        if declared_type and declared_type != card_type:
            return None
        card_id = str(getattr(song, id_field, "") or "").strip()
        if not card_id:
            return None
        return card_type, card_id

    @staticmethod
    def _card_result_ok(result: Any) -> bool:
        """Check whether a NapCat send_action response indicates success."""
        if not isinstance(result, dict):
            return False
        status = result.get("status")
        retcode = result.get("retcode")
        if status == "failed":
            return False
        if status == "ok":
            return retcode in (0, None)
        return retcode == 0

    async def _send_card(self, event: Any, song: Song) -> bool:
        """Send an OneBot music card through the QQ adapter when available."""
        payload = self._card_payload(song)
        if payload is None:
            return False
        session = getattr(event, "session", None)
        adapter_info = getattr(event, "adapter", None)
        if session is None or adapter_info is None:
            return False
        if getattr(adapter_info, "platform", "") != "QQ":
            return False
        adapter_name = str(getattr(session, "adapter_name", "") or "").strip()
        peer_id = str(
            getattr(session, "peer_id", "") or getattr(session, "session_id", "") or ""
        ).strip()
        if not adapter_name or not peer_id:
            return False
        adapter_mgr = getattr(self.ctx, "adapter_mgr", None)
        if adapter_mgr is None:
            return False
        card_type, card_id = payload
        try:
            adapter = adapter_mgr.get_adapter(adapter_name)
            if adapter is None:
                return False
            client = adapter.get_client()
            if client is None:
                return False
            params: dict[str, Any] = {
                "message": [
                    {"type": "music", "data": {"type": card_type, "id": card_id}}
                ]
            }
            is_group = (
                getattr(session, "session_type", "") == "gm"
                or getattr(event, "group", None) is not None
            )
            params["group_id" if is_group else "user_id"] = peer_id
            result = await client.send_action("send_msg", params)
        except Exception as exc:
            logger.warning(f"发送音乐卡片失败 {song.name}：{exc}")
            return False
        if not self._card_result_ok(result):
            logger.warning(f"发送音乐卡片被拒绝 {song.name}：{result}")
            return False
        return True

    @staticmethod
    def _data_url(data: bytes, mime: str) -> str:
        encoded = base64.b64encode(data).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    @staticmethod
    def _safe_file_name(name: str, artists: str, suffix: str) -> str:
        base = "_".join(part for part in (name, artists) if part) or "music"
        base = _INVALID_FILE_CHARS.sub("_", base).strip(" .") or "music"
        return f"{base[:120]}{suffix}"

    @staticmethod
    def _cover_map_for(player: BaseMusicPlayer, cover_urls: list[str]) -> list[str]:
        return list(dict.fromkeys(url for url in cover_urls if url))

    async def _build_cover_map(
        self, player: BaseMusicPlayer, cover_urls: list[str]
    ) -> dict[str, PILImage.Image]:
        """下载候选封面并解码为 Pillow 图片。"""
        cover_map: dict[str, PILImage.Image] = {}

        async def fetch_cover(cover_url: str) -> None:
            try:
                async with self._cover_slots:
                    data = await player.download_cover(cover_url)
                if data:
                    with PILImage.open(BytesIO(data)) as image:
                        cover_map[cover_url] = image.convert("RGB")
            except Exception as exc:
                logger.warning(f"加载封面失败 {cover_url}：{exc}")

        await asyncio.gather(
            *(fetch_cover(url) for url in self._cover_map_for(player, cover_urls))
        )
        return cover_map

    async def _fill_covers(
        self, player: BaseMusicPlayer, songs: list[Song]
    ) -> list[Song]:
        """为缺少封面的候选补齐元数据。"""

        async def fetch_missing(song: Song) -> Song:
            if song.cover_url:
                return song
            try:
                async with self._cover_slots:
                    return await player.fetch_extra(song)
            except Exception as exc:
                logger.warning(f"获取候选封面信息失败 {song.id}：{exc}")
                return song

        return list(await asyncio.gather(*(fetch_missing(song) for song in songs)))

    @staticmethod
    def format_candidate_text(player: BaseMusicPlayer, songs: list[Song]) -> str:
        """生成给模型和文本模式使用的候选清单。"""
        lines = [f"【{player.platform.display_name}】"]
        has_trial = False
        for index, song in enumerate(songs, 1):
            duration = format_duration(song.duration)
            suffix = f"（{duration}）" if duration else ""
            trial = "（试听）" if getattr(song, "is_trial", False) else ""
            if trial:
                has_trial = True
            lines.append(f"{index}. {song.name} - {song.artists or ''}{suffix}{trial}")
        if has_trial:
            lines.append("带“试听”的候选只提供试听片段，并非完整版。")
        return "\n".join(lines)

    async def send_candidate_image(
        self,
        sid: str,
        event: KiraMessageBatchEvent | None,
        player: BaseMusicPlayer,
        songs: list[Song],
    ) -> bool:
        """发送候选歌曲图片，失败时返回 False 由调用方降级。"""
        if not songs or not self._supports(event, "img"):
            return False
        try:
            song_items = await self._fill_covers(player, songs)
            cover_urls = [song.cover_url for song in song_items if song.cover_url]
            cover_map = await self._build_cover_map(player, cover_urls)
            image_bytes = await self.song_renderer.render_song_list_image(
                song_items, cover_map
            )
            result = await self._send(
                sid,
                [
                    Image(
                        self._data_url(image_bytes, "image/jpeg"),
                        mime="image/jpeg",
                        name="music_candidates.jpg",
                    )
                ],
            )
            return result.ok
        except Exception as exc:
            logger.warning(f"发送候选歌曲图片失败：{exc}")
            return False

    async def send_comment(
        self,
        sid: str,
        player: BaseMusicPlayer,
        song: Song,
    ) -> bool:
        """发送一条清理后的热门评论。"""
        try:
            song = await self.music_service.fetch_comments(player, song)
            if not song.comments:
                return False
            content = clean_comment_text(
                random.choice(song.comments).get("content", "")
            )
            if not content:
                return False
            result = await self._send(sid, [Text(content)])
            return result.ok
        except Exception as exc:
            logger.warning(f"发送歌曲评论失败：{exc}")
            return False

    async def send_lyrics_image(
        self,
        sid: str,
        event: KiraMessageBatchEvent | None,
        player: BaseMusicPlayer,
        song: Song,
    ) -> bool:
        """渲染并发送歌词图片。"""
        if not self._supports(event, "img"):
            return False
        try:
            if not song.lyrics:
                await player.fetch_lyrics(song)
            if song.lyrics:
                await player.resolve_lyrics(song)
            if not song.lyrics:
                logger.warning(f"【{song.name}】歌词获取失败")
                return False
            image_bytes = await asyncio.to_thread(
                self.lyrics_renderer.draw_lyrics, song.lyrics
            )
            result = await self._send(
                sid,
                [
                    Image(
                        self._data_url(image_bytes, "image/png"),
                        mime="image/png",
                        name="lyrics.png",
                    )
                ],
            )
            return result.ok
        except Exception as exc:
            logger.warning(f"【{song.name}】歌词渲染或发送失败：{exc}")
            return False

    async def send_song_detailed(
        self,
        sid: str,
        event: KiraMessageBatchEvent | None,
        player: BaseMusicPlayer,
        song: Song,
        modes: list[str] | None = None,
    ) -> tuple[bool, bool, str]:
        """按配置或指定方式发送歌曲，返回（是否发送成功，是否发评论，失败原因）。"""
        target_modes = list(modes) if modes else list(self.cfg.send_config.send_modes)
        if not target_modes:
            target_modes = ["text"]
        needs_audio = any(
            mode in ("record_link", "record_local", "file_link", "file_local")
            for mode in target_modes
        )
        needs_extra = needs_audio or "text" in target_modes

        if needs_extra and (not song.audio_url or not song.cover_url):
            try:
                song = await player.fetch_extra(song)
            except Exception as exc:
                logger.warning(f"补全歌曲信息失败 {song.id}：{exc}")

        if needs_audio and "card" not in target_modes and not song.audio_url:
            logger.warning(f"【{song.name}】没有可用的音频地址")
            return False, False, "没有可用的音频地址"

        logger.debug(
            f"发送歌曲：{player.platform.display_name} -> "
            f"{song.name}_{song.artists}，方式：{target_modes}"
        )
        sent = False
        for mode in target_modes:
            if mode == "card":
                if await self._send_card(event, song):
                    logger.debug("card 发送成功")
                    sent = True
                    break
                logger.debug("card 发送失败，尝试下一种")
                continue
            if mode in ("record_link", "record_local") and not self._supports(
                event, "record"
            ):
                continue
            if mode in ("file_link", "file_local") and not self._supports(
                event, "file"
            ):
                continue
            try:
                elements: list[Any]
                if mode == "record_link":
                    if not song.audio_url:
                        continue
                    elements = [
                        Record(
                            song.audio_url,
                            name=self._safe_file_name(
                                song.name or "", song.artists or "", ".mp3"
                            ),
                        )
                    ]
                elif mode == "record_local":
                    file_path = await player.download_audio(song, quality="standard")
                    if not file_path:
                        logger.error(f"【{song.name}】下载失败")
                        continue
                    elements = [
                        Record(
                            str(Path(file_path).resolve()),
                            name=self._safe_file_name(
                                song.name or "", song.artists or "", ".mp3"
                            ),
                        )
                    ]
                elif mode == "file_link":
                    if not song.audio_url:
                        continue
                    elements = [
                        File(
                            song.audio_url,
                            name=self._safe_file_name(
                                song.name or "", song.artists or "", ".mp3"
                            ),
                        )
                    ]
                elif mode == "file_local":
                    file_path = await player.download_audio(
                        song,
                        quality=getattr(player.platform_cfg, "quality", None),
                    )
                    if not file_path:
                        logger.error(f"【{song.name}】下载失败")
                        continue
                    path = Path(file_path).resolve()
                    elements = [
                        File(
                            str(path),
                            name=self._safe_file_name(
                                song.name or "", song.artists or "", path.suffix
                            ),
                        )
                    ]
                elif mode == "text":
                    if not song.audio_url:
                        continue
                    elements = [Text(song.audio_url)]
                else:
                    continue
            except Exception as exc:
                logger.error(f"{mode} 发送异常：{exc}")
                continue

            if getattr(song, "is_trial", False):
                elements = [Text(TRIAL_NOTICE), *elements]
            result = await self._send(sid, elements)
            if result.ok:
                logger.debug(f"{mode} 发送成功")
                sent = True
                break
            logger.debug(f"{mode} 发送失败，尝试下一种")

        if not sent:
            return (
                False,
                False,
                "所有发送方式都失败，或当前适配器不支持这些消息元素",
            )

        try:
            await self.music_service.store.record_play(player.platform.name, song)
        except Exception:
            logger.exception("发送歌曲后写入播放历史失败")

        comment_sent = False
        if self.cfg.send_config.enable_comments:
            comment_sent = await self.send_comment(sid, player, song)
        if self.cfg.send_config.enable_lyrics:
            await self.send_lyrics_image(sid, event, player, song)
        return True, comment_sent, ""

    async def send_song(
        self,
        sid: str,
        event: KiraMessageBatchEvent | None,
        player: BaseMusicPlayer,
        song: Song,
        modes: list[str] | None = None,
    ) -> tuple[bool, bool]:
        """按配置或指定方式发送歌曲，返回（是否发送成功，是否发评论）。"""
        sent, comment_sent, _ = await self.send_song_detailed(
            sid, event, player, song, modes=modes
        )
        return sent, comment_sent

    async def send_audio(
        self,
        sid: str,
        event: KiraMessageBatchEvent | None,
        *,
        path: Path | None = None,
        url: str | None = None,
        name: str = "",
        artist: str = "",
    ) -> bool:
        """发送已有本地音频或公开音频链接。"""
        file_path = Path(path).resolve() if path is not None else None
        audio_url = (url or "").strip()
        if file_path is not None and not file_path.is_file():
            raise ValueError(f"Audio file does not exist: {file_path}")
        if file_path is None and not audio_url:
            raise ValueError("A local audio path or public URL is required")

        base_name = "_".join(part for part in (name.strip(), artist.strip()) if part)
        if not base_name:
            base_name = file_path.stem if file_path is not None else "audio"
        suffix = file_path.suffix if file_path is not None else ".mp3"
        file_name = self._safe_file_name(base_name, "", suffix)

        for mode in self.cfg.send_config.send_modes:
            if mode in ("record_link", "record_local") and not self._supports(
                event, "record"
            ):
                continue
            if mode in ("file_link", "file_local") and not self._supports(
                event, "file"
            ):
                continue
            try:
                if mode == "record_local" and file_path is not None:
                    elements = [Record(str(file_path), name=file_name)]
                elif mode == "record_link" and audio_url:
                    elements = [Record(audio_url, name=file_name)]
                elif mode == "file_local" and file_path is not None:
                    elements = [File(str(file_path), name=file_name)]
                elif mode == "file_link" and audio_url:
                    elements = [File(audio_url, name=file_name)]
                elif mode == "text" and audio_url:
                    elements = [Text(audio_url)]
                else:
                    continue
            except Exception as exc:
                logger.error(f"{mode} 音频发送异常：{exc}")
                continue
            result = await self._send(sid, elements)
            if result.ok:
                return True
        return False
