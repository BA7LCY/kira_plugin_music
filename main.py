from __future__ import annotations

from pathlib import Path
from typing import Any

from core.chat import KiraMessageBatchEvent
from core.plugin import (
    BasePlugin,
    PageMenu,
    PluginPage,
    Priority,
    ToolCallContext,
    on,
    register,
)
from core.plugin import (
    logger as kira_logger,
)
from core.prompt_manager import Prompt
from fastapi import Request

from .core.candidates import CandidateCache
from .core.config import PluginConfig
from .core.logging import set_logger_sink
from .core.lyrics_renderer import LyricsRenderer
from .core.music_service import MusicService
from .core.song_renderer import CardRenderer
from .core.temp_cleanup import TempFileCleaner
from .kira.actions import MusicActions
from .kira.notifications import (
    TOOL_GUARD_TEXT,
    NotificationTarget,
    build_notification_prompt,
    find_notifications,
    publish_notification,
)
from .kira.sender import MusicSender
from .kira.tasks import TaskManager
from .kira.web_api import MusicWebApi


class MusicPlugin(BasePlugin):
    """KiraAI 聚合点歌插件入口：只注册工具、页面、接口和完成通知钩子。"""

    def __init__(self, ctx: Any, cfg: dict[str, Any]):
        super().__init__(ctx, cfg)
        self._config: PluginConfig | None = None
        self._music_service: MusicService | None = None
        self._lyrics_renderer: LyricsRenderer | None = None
        self._song_renderer: CardRenderer | None = None
        self._sender: MusicSender | None = None
        self._candidates: CandidateCache | None = None
        self._tasks: TaskManager | None = None
        self._actions: MusicActions | None = None
        self._web: MusicWebApi | None = None
        self._temp_cleaner: TempFileCleaner | None = None
        self._notified_tasks: set[str] = set()
        self._terminated = False

    async def initialize(self) -> None:
        set_logger_sink(kira_logger)
        self._terminated = False
        data_dir = self.ctx.get_plugin_data_dir()
        if data_dir is None:
            raise RuntimeError("无法获取音乐插件数据目录")
        plugin_dir = Path(__file__).resolve().parent
        self._config = PluginConfig(self.plugin_cfg, data_dir, plugin_dir=plugin_dir)
        self._temp_cleaner = TempFileCleaner(
            self._config.temp_dir, self._config.send_config.temp_ttl_hours
        )
        self._music_service = MusicService(self._config)
        await self._music_service.initialize()
        self._lyrics_renderer = LyricsRenderer(self._config)
        self._song_renderer = CardRenderer(self._config)
        self._sender = MusicSender(
            self.ctx,
            self._config,
            self._music_service,
            self._lyrics_renderer,
            self._song_renderer,
        )
        self._candidates = CandidateCache(
            ttl_seconds=self._config.search_config.candidate_ttl_minutes * 60
        )
        self._tasks = TaskManager()
        self._actions = MusicActions(
            config=self._config,
            service=self._music_service,
            sender=self._sender,
            candidates=self._candidates,
            tasks=self._tasks,
            notify=self._publish_notification,
        )
        self._web = MusicWebApi(self._config, self._music_service)
        await self._run_startup_temp_cleanup()
        if self._temp_cleaner.enabled:
            self._tasks.submit(self._temp_cleaner.run(), name="music_temp_cleanup")
        kira_logger.info("KiraAI 聚合点歌插件已初始化")

    async def terminate(self) -> None:
        """关闭后台任务、发送器与音源，可重复调用。"""
        if self._terminated:
            return
        self._terminated = True
        if self._tasks is not None:
            try:
                await self._tasks.cancel_all()
            except Exception:
                kira_logger.exception("停止音乐插件后台任务失败")
            finally:
                self._tasks = None
        if self._candidates is not None:
            self._candidates.clear_all()
            self._candidates = None
        if self._sender is not None:
            try:
                await self._sender.close()
            except Exception:
                kira_logger.exception("关闭音乐发送器失败")
            finally:
                self._sender = None
        if self._music_service is not None:
            try:
                await self._music_service.close()
            except Exception:
                kira_logger.exception("关闭音乐服务失败")
            finally:
                self._music_service = None
        self._notified_tasks.clear()
        self._actions = None
        self._web = None
        self._config = None
        self._lyrics_renderer = None
        self._song_renderer = None
        self._temp_cleaner = None

    async def _run_startup_temp_cleanup(self) -> None:
        """启动时清理一次过期的临时音频；失败只记日志。"""
        cleaner = self._temp_cleaner
        if cleaner is None:
            return
        try:
            await cleaner.cleanup_once()
        except Exception:
            kira_logger.exception("启动时清理临时音频文件失败")

    async def _publish_notification(
        self,
        target: NotificationTarget,
        task_id: str,
        facts: dict[str, Any],
    ) -> None:
        await publish_notification(self.ctx, target, task_id, facts)

    def _web_api(self) -> MusicWebApi:
        if self._web is None:
            raise RuntimeError("音乐插件尚未初始化")
        return self._web

    @on.llm_request(priority=Priority.MEDIUM)
    async def hook_llm_request(
        self,
        event: KiraMessageBatchEvent,
        req: Any,
        tag_set: Any,
        *_args: Any,
        **_kwargs: Any,
    ) -> None:
        """把后台失败结果作为非持久提示交给主模型，由模型按人设说明。"""
        del tag_set
        if self._actions is None:
            return
        for marker, facts in find_notifications(event):
            if marker in self._notified_tasks:
                continue
            self._notified_tasks.add(marker)
            if len(self._notified_tasks) > 512:
                self._notified_tasks.clear()
                self._notified_tasks.add(marker)
            user_prompt = getattr(req, "user_prompt", None)
            if user_prompt is None:
                continue
            user_prompt.append(
                Prompt(
                    build_notification_prompt(facts),
                    name="kira_music_result",
                    source="kira_plugin_music",
                    persist=False,
                )
            )

    @on.tool_call(priority=Priority.HIGH)
    async def hook_tool_call(
        self,
        ctx: ToolCallContext,
        *_args: Any,
        **_kwargs: Any,
    ) -> None:
        """完成通知轮只允许模型说话，阻止它再次调用工具或重发媒体。"""
        if self._actions is None:
            return
        event = getattr(ctx, "event", None)
        if find_notifications(event):
            ctx.set_result(TOOL_GUARD_TEXT)

    @register.tool(
        name="search_music",
        description=(
            "搜索歌曲并返回候选，不播放。普通点歌先调用 play_music。"
            "点歌失败后纠正歌名、查找指定版本时默认静默搜索；"
            "仅当用户明确要求查看候选或列出版本时传 show_candidates=true。"
        ),
        params={
            "type": "object",
            "properties": {
                "song_name": {
                    "type": "string",
                    "description": "要搜索的歌名或关键词。",
                },
                "artist": {
                    "type": "string",
                    "description": "可选的歌手名，用于过滤匹配。",
                },
                "platform": {
                    "type": "string",
                    "description": (
                        "可选的音源标识或显示名；省略时按优先级自动回退，"
                        "并跳过只提供试听的音源。Apple Music 需明确传 apple。"
                    ),
                },
                "show_candidates": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "是否向用户展示候选图。默认 false，只把候选返回给你。"
                        "仅用户明确想看列表时传 true，仍受图片配置限制。"
                    ),
                },
            },
            "required": ["song_name"],
        },
    )
    async def tool_search_music(
        self,
        event: KiraMessageBatchEvent,
        song_name: str,
        artist: str = "",
        platform: str = "",
        show_candidates: bool = False,
    ) -> str:
        if self._actions is None:
            return "音乐插件尚未初始化。"
        return await self._actions.search_music(
            event,
            song_name,
            artist=artist,
            platform=platform,
            show_candidates=show_candidates,
        )

    @register.tool(
        name="play_music",
        description=(
            "点歌或播放请求直接调用本工具；按歌名（可附歌手、音源）搜索并发送最匹配的一首。"
            "不要先调用 search_music。"
        ),
        params={
            "type": "object",
            "properties": {
                "song_name": {
                    "type": "string",
                    "description": "要点的歌名；与 candidate_index 二选一。",
                },
                "artist": {
                    "type": "string",
                    "description": "可选的歌手名。",
                },
                "platform": {
                    "type": "string",
                    "description": "可选的音源标识或显示名。",
                },
                "candidate_index": {
                    "type": "integer",
                    "description": "search_music 返回的候选编号，从 1 开始。",
                },
                "selection_id": {
                    "type": "string",
                    "description": "可选的候选批次；候选列表更新后用于校验。",
                },
                "send_mode": {
                    "type": "string",
                    "description": (
                        "可选发送方式。file=音频文件（先本地文件，失败再用文件链接），"
                        "voice=语音（先本地语音，失败再用语音链接），link=文本链接，"
                        "card=QQ 音乐卡片（仅 QQ 平台，部分音源可用，失败会自动尝试下一种）；"
                        "也可直接写 file_local、file_link、record_local、record_link、text、card。"
                        "用户要文件时必须传 file；不传则按插件配置顺序。"
                    ),
                },
            },
            "required": [],
        },
    )
    async def tool_play_music(
        self,
        event: KiraMessageBatchEvent,
        song_name: str = "",
        artist: str = "",
        platform: str = "",
        candidate_index: int | str | None = None,
        selection_id: str = "",
        send_mode: str = "",
    ) -> str:
        if self._actions is None:
            return "音乐插件尚未初始化。"
        return await self._actions.play_music(
            event,
            song_name=song_name,
            artist=artist,
            platform=platform,
            candidate_index=candidate_index,
            selection_id=selection_id,
            send_mode=send_mode,
        )

    @register.tool(
        name="get_lyrics",
        description=(
            "按歌名查询歌词并返回歌词正文。用户明确要歌词时使用；"
            "不要编造歌词，找不到就如实说明。"
        ),
        params={
            "type": "object",
            "properties": {
                "song_name": {
                    "type": "string",
                    "description": "要查询歌词的歌名。",
                },
                "artist": {
                    "type": "string",
                    "description": "可选的歌手名。",
                },
                "platform": {
                    "type": "string",
                    "description": "可选的音源标识或显示名。",
                },
            },
            "required": ["song_name"],
        },
    )
    async def tool_get_lyrics(
        self,
        event: KiraMessageBatchEvent,
        song_name: str,
        artist: str = "",
        platform: str = "",
    ) -> str:
        if self._actions is None:
            return "音乐插件尚未初始化。"
        return await self._actions.get_lyrics(
            event, song_name, artist=artist, platform=platform
        )

    @register.tool(
        name="get_listening_room",
        description=(
            "返回配置好的听歌房链接。用户想一起听歌时使用；"
            "未配置就如实说明，不要编造链接。"
        ),
        params={"type": "object", "properties": {}},
    )
    async def tool_get_listening_room(self, event: KiraMessageBatchEvent) -> str:
        del event
        if self._actions is None:
            return "音乐插件尚未初始化。"
        return self._actions.get_listening_room()

    @register.page(
        route="/music",
        auth=True,
        menu=PageMenu(
            label={"zh": "聚合点歌", "en": "Music"},
            icon="Headset",
            order=120,
        ),
    )
    def page_music(self) -> PluginPage:
        return PluginPage.from_folder("./web/music")

    @register.api("GET", "/sources", auth=True, summary="List enabled music sources")
    async def api_sources(self) -> Any:
        return await self._web_api().list_sources()

    @register.api("GET", "/logins", auth=True, summary="List QR login providers")
    async def api_logins(self) -> Any:
        return await self._web_api().list_logins()

    @register.api("POST", "/logins/{platform}", auth=True, summary="Start QR login")
    async def api_start_login(self, platform: str) -> Any:
        return await self._web_api().start_login(platform)

    @register.api("POST", "/search", auth=True, summary="Search music")
    async def api_search(self, request: Request) -> Any:
        return await self._web_api().search(request)

    @register.api("POST", "/play", auth=True, summary="Resolve a song for playback")
    async def api_play(self, request: Request) -> Any:
        return await self._web_api().play(request)

    @register.api("POST", "/lyrics", auth=True, summary="Query lyrics")
    async def api_lyrics(self, request: Request) -> Any:
        return await self._web_api().lyrics(request)

    @register.api("GET", "/favorites", auth=True, summary="List favorites")
    async def api_favorites(self, request: Request) -> Any:
        return await self._web_api().list_favorites(request)

    @register.api("POST", "/favorites", auth=True, summary="Set favorite state")
    async def api_set_favorite(self, request: Request) -> Any:
        return await self._web_api().set_favorite(request)

    @register.api("GET", "/history", auth=True, summary="List play history")
    async def api_history(self, request: Request) -> Any:
        return await self._web_api().list_history(request)

    @register.api("POST", "/history", auth=True, summary="Record a play")
    async def api_record_play(self, request: Request) -> Any:
        return await self._web_api().record_play(request)

    @register.api("POST", "/history/clear", auth=True, summary="Clear play history")
    async def api_clear_history(self) -> Any:
        return await self._web_api().clear_history()

    @register.api(
        "GET", "/history/random", auth=True, summary="Get a random history item"
    )
    async def api_random_history(self, request: Request) -> Any:
        return await self._web_api().random_history(request)

    @register.api(
        "POST", "/history/{song_id}/delete", auth=True, summary="Delete a history item"
    )
    async def api_delete_history(self, song_id: str) -> Any:
        return await self._web_api().delete_history(song_id)

    @register.api("GET", "/playlists", auth=True, summary="List playlists")
    async def api_playlists(self, request: Request) -> Any:
        return await self._web_api().list_playlists(request)

    @register.api("POST", "/playlists", auth=True, summary="Create a playlist")
    async def api_create_playlist(self, request: Request) -> Any:
        return await self._web_api().create_playlist(request)

    @register.api(
        "POST", "/playlists/import", auth=True, summary="Import a remote playlist"
    )
    async def api_import_playlist(self, request: Request) -> Any:
        return await self._web_api().import_playlist(request)

    @register.api(
        "GET", "/playlists/{playlist_id}", auth=True, summary="Get a playlist"
    )
    async def api_get_playlist(self, playlist_id: str) -> Any:
        return await self._web_api().get_playlist(playlist_id)

    @register.api(
        "POST",
        "/playlists/{playlist_id}/rename",
        auth=True,
        summary="Rename a playlist",
    )
    async def api_rename_playlist(self, playlist_id: str, request: Request) -> Any:
        return await self._web_api().rename_playlist(playlist_id, request)

    @register.api(
        "POST",
        "/playlists/{playlist_id}/delete",
        auth=True,
        summary="Delete a playlist",
    )
    async def api_delete_playlist(self, playlist_id: str) -> Any:
        return await self._web_api().delete_playlist(playlist_id)

    @register.api(
        "GET",
        "/playlists/{playlist_id}/songs",
        auth=True,
        summary="List playlist songs",
    )
    async def api_playlist_songs(self, playlist_id: str, request: Request) -> Any:
        return await self._web_api().list_playlist_songs(playlist_id, request)

    @register.api(
        "POST",
        "/playlists/{playlist_id}/songs",
        auth=True,
        summary="Add a song to a playlist",
    )
    async def api_add_playlist_song(self, playlist_id: str, request: Request) -> Any:
        return await self._web_api().add_playlist_song(playlist_id, request)

    @register.api(
        "POST",
        "/playlists/{playlist_id}/songs/{song_id}/remove",
        auth=True,
        summary="Remove a song from a playlist",
    )
    async def api_remove_playlist_song(self, playlist_id: str, song_id: str) -> Any:
        return await self._web_api().remove_playlist_song(playlist_id, song_id)

    @register.api(
        "POST",
        "/playlists/{playlist_id}/order",
        auth=True,
        summary="Reorder playlist songs",
    )
    async def api_reorder_playlist(self, playlist_id: str, request: Request) -> Any:
        return await self._web_api().reorder_playlist_songs(playlist_id, request)
