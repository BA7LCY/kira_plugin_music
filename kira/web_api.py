from __future__ import annotations

import asyncio
import base64
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from ..core.config import PluginConfig
from ..core.logging import logger
from ..core.model import Song


def _error(message: str, status_code: int = 400) -> JSONResponse:
    """返回与旧 WebController 一致的错误数据体。"""
    return JSONResponse(
        {"status": "error", "message": message, "data": None},
        status_code=status_code,
    )


def _positive_id(value: Any, name: str) -> int:
    """把路径或请求体中的 ID 校验成正的 SQLite 整数。"""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{name} must be a positive integer")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a positive integer") from None
    if not 0 < number <= 2**63 - 1:
        raise ValueError(f"{name} must be a positive SQLite integer")
    return number


def _pagination(request: Request) -> tuple[int, int]:
    """读取并校验列表接口的 limit 和 offset。"""
    try:
        limit = int(request.query_params.get("limit", "50"))
        offset = int(request.query_params.get("offset", "0"))
    except (TypeError, ValueError):
        raise ValueError("limit and offset must be integers") from None
    if not 1 <= limit <= 200 or not 0 <= offset <= 2**63 - 1:
        raise ValueError("limit must be between 1 and 200; offset must be nonnegative")
    return limit, offset


async def _read_json(request: Request) -> Any:
    """读取 JSON 请求体；非法 JSON 按空对象处理，与旧接口一致。"""
    try:
        return await request.json()
    except Exception:
        return {}


class MusicWebApi:
    """插件 WebUI 的 JSON 接口，保持旧版的数据结构与错误文案。"""

    def __init__(self, config: PluginConfig, service: Any):
        self.config = config
        self.service = service
        self.store = service.store
        self._login_states: dict[str, dict[str, Any]] = {}
        self._login_locks = {
            "qqmusic": asyncio.Lock(),
            "kugou": asyncio.Lock(),
        }

    def _serialize_song(self, player: str, song: Song) -> dict[str, Any]:
        """把 Song 转成前端使用的公开字段。"""
        return {
            "id": str(song.id).strip(),
            "source": (song.source or player).strip().lower(),
            "player": player,
            "available": self.service.get_player(player) is not None,
            "name": song.name,
            "artists": song.artists,
            "duration": song.duration,
            "cover_url": song.cover_url,
            "page_url": song.page_url,
            "audio_url": song.audio_url,
            "card_type": song.card_type,
            "quality": song.quality,
            "note": song.note,
            "album_id": song.album_id,
            "album_audio_id": song.album_audio_id,
        }

    async def _serialize_entries(
        self, entries: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """为一批条目补充收藏状态，只查询一次收藏集合。"""
        favorites = await self.store.favorite_keys()
        result: list[dict[str, Any]] = []
        for entry in entries:
            song = self._serialize_song(entry["player"], entry["song"])
            song["is_favorite"] = (
                song["player"],
                song["source"],
                song["id"],
            ) in favorites
            result.append(entry | {"song": song})
        return result

    async def _read_song(self, payload: Any) -> tuple[str, Song]:
        """读取已保存歌曲引用或校验歌曲元数据。"""
        if not isinstance(payload, dict):
            raise ValueError("request body must be an object")
        if "stored_song_id" in payload:
            song_id = _positive_id(payload["stored_song_id"], "stored_song_id")
            entry = await self.store.get_song(song_id)
            if entry is None:
                raise LookupError("stored song does not exist")
            return entry["player"], entry["song"]
        data = payload.get("song", payload)
        if not isinstance(data, dict):
            raise ValueError("song must be an object")
        song_id = data.get("id", data.get("song_id"))
        if isinstance(song_id, bool) or not isinstance(song_id, (str, int)):
            raise ValueError("song id must be a string or integer")
        song_id = str(song_id).strip()
        if not song_id or len(song_id) > 128:
            raise ValueError("song id must contain 1 to 128 characters")
        player = data.get("player", data.get("platform"))
        if not isinstance(player, str) or not player.strip() or len(player) > 64:
            raise ValueError("player must contain 1 to 64 characters")
        player = player.strip().lower()
        adapter = self.service.get_player(player)
        if adapter is not None:
            player = adapter.platform.name
        metadata: dict[str, Any] = {}
        for name in (
            "source",
            "name",
            "artists",
            "cover_url",
            "page_url",
            "audio_url",
            "card_type",
            "quality",
            "note",
            "duration",
            "album_id",
            "album_audio_id",
        ):
            value = data.get(name)
            if value is None:
                continue
            if name in {"duration", "album_id", "album_audio_id"}:
                if type(value) is not int or not 0 <= value <= 2**63 - 1:
                    raise ValueError(f"{name} must be a nonnegative integer")
            elif not isinstance(value, str) or len(value) > 4096:
                raise ValueError(f"{name} must be a string of at most 4096 characters")
            metadata[name] = value
        metadata["source"] = (
            metadata.get("source") or player
        ).strip().lower() or player
        return player, Song(id=song_id, **metadata)

    async def list_sources(self) -> dict[str, Any]:
        players = self.service.get_players_by_priority()
        return {
            "sources": [
                {
                    "name": player.platform.name,
                    "display_name": player.platform.display_name,
                    "supports_playlist_import": bool(player.supports_playlist_import),
                }
                for player in players
            ]
        }

    async def list_logins(self) -> dict[str, Any]:
        configured_players = set(self.config.players.keys())
        providers: list[dict[str, Any]] = []
        for name, display_name in (
            ("qqmusic", "QQ Music"),
            ("kugou", "KuGou Music"),
        ):
            if name not in configured_players:
                continue
            player_config = getattr(self.config.players, name)
            cookies = player_config.cookies or ""
            if name == "qqmusic":
                configured = bool(player_config.uin) and (
                    "qqmusic_key=" in cookies or "qm_keyst=" in cookies
                )
            else:
                configured = "token=" in cookies and "userid=" in cookies
            state = self._login_states.get(name, {})
            status = state.get("status") or "idle"
            providers.append(
                {
                    "name": name,
                    "display_name": display_name,
                    "configured": configured,
                    "status": status,
                    "qr_code": state.get("qr_code")
                    if status in {"starting", "waiting"}
                    else None,
                }
            )
        return {"platforms": providers}

    async def start_login(self, platform: str) -> dict[str, Any] | JSONResponse:
        platform = (platform or "").strip().lower()
        if platform not in self._login_locks:
            return _error("unsupported music login provider")
        if platform not in self.config.players:
            return _error("music login provider is not configured", status_code=404)
        lock = self._login_locks[platform]
        async with lock:
            current = self._login_states.get(platform, {})
            if current.get("status") in {"starting", "waiting"}:
                return {"status": current["status"]}
            state: dict[str, Any] = {"status": "starting", "qr_code": None}
            self._login_states[platform] = state

            async def on_qr(image: bytes) -> None:
                if not image:
                    state["status"] = "error"
                    state["qr_code"] = None
                    return
                state["qr_code"] = "data:image/png;base64," + base64.b64encode(
                    image
                ).decode("ascii")
                state["status"] = "waiting"

            async def on_message(message: str) -> None:
                if "成功" in message:
                    state["status"] = "success"
                elif "过期" in message or "超时" in message:
                    state["status"] = "expired"
                elif "已有" in message:
                    state["status"] = "busy"
                elif "失败" in message or "无法" in message:
                    state["status"] = "error"
                else:
                    state["status"] = "waiting"
                if state["status"] not in {"starting", "waiting"}:
                    state["qr_code"] = None

            try:
                await self.service.start_login(platform, on_qr, on_message)
            except ValueError as exc:
                state["status"] = "error"
                state["qr_code"] = None
                return _error(str(exc))
            except Exception as exc:
                state["status"] = "error"
                state["qr_code"] = None
                logger.warning(
                    f"Plugin music view could not start {platform} login: {exc}"
                )
                return _error("failed to start music login", status_code=502)
            if state["status"] == "starting":
                state["status"] = "error"
                state["qr_code"] = None
            return {"status": state["status"]}

    async def search(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        if not isinstance(payload, dict):
            payload = {}
        query = payload.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            return _error("query must contain 1 to 200 characters")
        platform = payload.get("platform", "")
        if not isinstance(platform, str):
            return _error("platform must be a string")
        platform = platform.strip()
        try:
            result = await self.service.search_songs(
                query.strip(),
                platform=platform,
                limit=100,
                fallback=not platform,
                require_match=False,
            )
        except ValueError as exc:
            return _error(str(exc))
        songs: list[dict[str, Any]] = []
        if result.player is not None:
            entries = [
                {"player": result.player.platform.name, "song": song}
                for song in result.songs
            ]
            songs = [entry["song"] for entry in await self._serialize_entries(entries)]
        return {
            "source": result.player.platform.display_name if result.player else None,
            "attempted_sources": result.attempted_sources,
            "songs": songs,
        }

    async def play(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        try:
            player_name, song = await self._read_song(payload)
        except ValueError as exc:
            return _error(str(exc))
        except LookupError as exc:
            return _error(str(exc), status_code=404)
        player = self.service.get_player(player_name)
        if player is None:
            return _error("music source is unavailable", status_code=404)
        try:
            song = await self.service.resolve_song(player, song)
        except Exception as exc:
            logger.warning(
                f"Plugin music view failed to resolve audio from {player_name}: {exc}"
            )
            return _error("failed to resolve audio", status_code=502)
        if not song.audio_url:
            return _error("audio is unavailable for this song", status_code=502)
        serialized = await self._serialize_entries(
            [{"player": player.platform.name, "song": song}]
        )
        return {
            "audio_url": song.audio_url,
            "source": player.platform.display_name,
            "song": serialized[0]["song"],
        }

    async def lyrics(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        if not isinstance(payload, dict):
            payload = {}
        query = payload.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            return _error("query must contain 1 to 200 characters")
        artist = payload.get("artist", "")
        platform = payload.get("platform", "")
        if not isinstance(artist, str) or not isinstance(platform, str):
            return _error("artist and platform must be strings")
        artist = artist.strip()
        platform = platform.strip()
        try:
            result = await self.service.find_lyrics(
                query.strip(),
                artist=artist,
                platform=platform,
                fallback=not platform,
            )
        except ValueError as exc:
            return _error(str(exc))
        song = result.best_song
        if song is None or not song.lyrics:
            return {
                "lyrics": None,
                "attempted_sources": result.attempted_sources,
            }
        return {
            "lyrics": song.lyrics,
            "source": result.player.platform.display_name if result.player else None,
        }

    async def list_favorites(self, request: Request) -> dict[str, Any] | JSONResponse:
        try:
            limit, offset = _pagination(request)
        except ValueError as exc:
            return _error(str(exc))
        entries, total = await self.store.list_favorites(limit=limit, offset=offset)
        return {
            "items": await self._serialize_entries(entries),
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def set_favorite(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        favorite = payload.get("favorite") if isinstance(payload, dict) else None
        if type(favorite) is not bool:
            return _error("favorite must be a boolean")
        try:
            player, song = await self._read_song(payload)
            song_id = await self.store.set_favorite(player, song, favorite)
        except ValueError as exc:
            return _error(str(exc))
        except LookupError as exc:
            return _error(str(exc), status_code=404)
        return {"song_id": song_id, "is_favorite": favorite}

    async def list_history(self, request: Request) -> dict[str, Any] | JSONResponse:
        try:
            limit, offset = _pagination(request)
        except ValueError as exc:
            return _error(str(exc))
        filters = {
            "player": request.query_params.get("player"),
            "source": request.query_params.get("source"),
        }
        entries = await self.store.list_history(limit=limit, offset=offset, **filters)
        total = await self.store.count_history(**filters)
        return {
            "items": await self._serialize_entries(entries),
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def random_history(self, request: Request) -> dict[str, Any] | JSONResponse:
        filters = {
            "player": request.query_params.get("player"),
            "source": request.query_params.get("source"),
        }
        entries = await self.store.list_history(limit=1, random_order=True, **filters)
        item = None
        if entries:
            item = (await self._serialize_entries([entries[0]]))[0]
        return {"item": item}

    async def record_play(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        try:
            player, song = await self._read_song(payload)
            song_id = await self.store.record_play(player, song)
        except ValueError as exc:
            return _error(str(exc))
        except LookupError as exc:
            return _error(str(exc), status_code=404)
        return {"song_id": song_id}

    async def delete_history(self, song_id: str) -> dict[str, Any] | JSONResponse:
        try:
            numeric_id = _positive_id(song_id, "song_id")
            entry = await self.store.get_song(numeric_id)
            if entry is None or not await self.store.delete_history(
                entry["player"],
                entry["song"].id,
                source=entry["song"].source,
            ):
                return _error("history entry does not exist", status_code=404)
        except ValueError as exc:
            return _error(str(exc))
        return {"deleted": True}

    async def clear_history(self) -> dict[str, Any]:
        return {"deleted": await self.store.clear_history()}

    async def list_playlists(self, request: Request) -> dict[str, Any] | JSONResponse:
        try:
            limit, offset = _pagination(request)
        except ValueError as exc:
            return _error(str(exc))
        items = await self.store.list_playlists(limit=limit, offset=offset)
        return {
            "items": items,
            "total": await self.store.count_playlists(),
            "limit": limit,
            "offset": offset,
        }

    async def create_playlist(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        name = payload.get("name") if isinstance(payload, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            return _error("name must contain 1 to 200 characters")
        playlist_id = await self.store.create_playlist(name.strip())
        playlist = await self.store.get_playlist(playlist_id)
        if playlist is None:
            return _error("playlist creation failed", status_code=500)
        return JSONResponse(content=playlist, status_code=201)

    async def import_playlist(self, request: Request) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        if not isinstance(payload, dict):
            payload = {}
        reference = payload.get("reference")
        if (
            not isinstance(reference, str)
            or not reference.strip()
            or len(reference) > 2000
        ):
            return _error("reference must contain 1 to 2000 characters")
        platform = payload.get("platform", "")
        if not isinstance(platform, str) or len(platform) > 100:
            return _error("platform must be a string of at most 100 characters")
        platform = platform.strip()
        try:
            player, remote = await self.service.fetch_playlist(
                reference.strip(), platform=platform, limit=1000
            )
            name = (remote.name or "").strip()[:200] or (
                f"Imported playlist {remote.id}"
            )
            playlist_id, imported, duplicates = await self.store.import_playlist(
                name, player.platform.name, remote.songs
            )
            playlist = await self.store.get_playlist(playlist_id)
        except (ValueError, NotImplementedError) as exc:
            return _error(str(exc))
        except RuntimeError as exc:
            return _error(str(exc), status_code=502)
        return JSONResponse(
            content={
                "playlist": playlist,
                "source": player.platform.name,
                "source_playlist_id": remote.id,
                "imported": imported,
                "duplicates": duplicates,
            },
            status_code=201,
        )

    async def get_playlist(self, playlist_id: str) -> dict[str, Any] | JSONResponse:
        try:
            numeric_id = _positive_id(playlist_id, "playlist_id")
        except ValueError as exc:
            return _error(str(exc))
        playlist = await self.store.get_playlist(numeric_id)
        if playlist is None:
            return _error("playlist does not exist", status_code=404)
        return playlist

    async def rename_playlist(
        self, playlist_id: str, request: Request
    ) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        name = payload.get("name") if isinstance(payload, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            return _error("name must contain 1 to 200 characters")
        try:
            numeric_id = _positive_id(playlist_id, "playlist_id")
            updated = await self.store.rename_playlist(numeric_id, name.strip())
        except ValueError as exc:
            return _error(str(exc))
        if not updated:
            return _error("playlist does not exist", status_code=404)
        return {"updated": True}

    async def delete_playlist(self, playlist_id: str) -> dict[str, Any] | JSONResponse:
        try:
            numeric_id = _positive_id(playlist_id, "playlist_id")
            deleted = await self.store.delete_playlist(numeric_id)
        except ValueError as exc:
            return _error(str(exc))
        if not deleted:
            return _error("playlist does not exist", status_code=404)
        return {"deleted": True}

    async def list_playlist_songs(
        self, playlist_id: str, request: Request
    ) -> dict[str, Any] | JSONResponse:
        try:
            numeric_id = _positive_id(playlist_id, "playlist_id")
            limit, offset = _pagination(request)
            entries = await self.store.list_playlist_songs(
                numeric_id, limit=limit, offset=offset
            )
            playlist = await self.store.get_playlist(numeric_id)
            if playlist is None:
                return _error("playlist does not exist", status_code=404)
        except ValueError as exc:
            return _error(str(exc))
        except LookupError as exc:
            return _error(str(exc), status_code=404)
        return {
            "items": await self._serialize_entries(entries),
            "total": playlist["song_count"],
            "limit": limit,
            "offset": offset,
        }

    async def add_playlist_song(
        self, playlist_id: str, request: Request
    ) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        try:
            numeric_id = _positive_id(playlist_id, "playlist_id")
            player, song = await self._read_song(payload)
            added = await self.store.add_playlist_song(numeric_id, player, song)
        except ValueError as exc:
            return _error(str(exc))
        except LookupError as exc:
            return _error(str(exc), status_code=404)
        return {"added": added}

    async def remove_playlist_song(
        self, playlist_id: str, song_id: str
    ) -> dict[str, Any] | JSONResponse:
        try:
            playlist_numeric = _positive_id(playlist_id, "playlist_id")
            song_numeric = _positive_id(song_id, "song_id")
            deleted = await self.store.remove_playlist_song(
                playlist_numeric, song_numeric
            )
        except ValueError as exc:
            return _error(str(exc))
        if not deleted:
            return _error("playlist song does not exist", status_code=404)
        return {"deleted": True}

    async def reorder_playlist_songs(
        self, playlist_id: str, request: Request
    ) -> dict[str, Any] | JSONResponse:
        payload = await _read_json(request)
        if not isinstance(payload, dict):
            payload = {}
        song_ids = payload.get("song_ids")
        if not isinstance(song_ids, list):
            return _error("song_ids must be an array of local song IDs")
        try:
            numeric_id = _positive_id(playlist_id, "playlist_id")
            ids = [_positive_id(value, "song_ids item") for value in song_ids]
            await self.store.reorder_playlist_songs(numeric_id, ids)
        except ValueError as exc:
            return _error(str(exc))
        except LookupError as exc:
            return _error(str(exc), status_code=404)
        return {"updated": True}
