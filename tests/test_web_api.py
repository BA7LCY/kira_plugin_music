from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest


class FakeRequest:
    def __init__(self, payload=None, query=None, invalid_json=False):
        self._payload = {} if payload is None else payload
        self.query_params = query or {}
        self._invalid_json = invalid_json

    async def json(self):
        if self._invalid_json:
            raise ValueError("invalid json")
        return self._payload


class FakePlatform:
    def __init__(self, name="netease", display_name="网易云音乐"):
        self.name = name
        self.display_name = display_name


class FakePlayer:
    def __init__(self, name="netease", display_name="网易云音乐"):
        self.platform = FakePlatform(name, display_name)
        self.supports_playlist_import = True
        self.platform_cfg = SimpleNamespace(quality="standard")


class FakeService:
    def __init__(self, store):
        self.store = store
        self.players = [FakePlayer()]
        self.search_result = None
        self.lyrics_result = None
        self.resolve_result = None
        self.resolve_error = None
        self.remote_playlist = None
        self.fetch_playlist_error = None
        self.start_login_error = None
        self.start_login_calls = []
        self.search_calls = []
        self.lyrics_calls = []

    def get_player(self, name):
        for player in self.players:
            if name in {player.platform.name, player.platform.display_name}:
                return player
        return None

    def get_players_by_priority(self):
        return list(self.players)

    async def search_songs(self, query, **kwargs):
        self.search_calls.append((query, kwargs))
        if isinstance(self.search_result, Exception):
            raise self.search_result
        return self.search_result

    async def find_lyrics(self, query, **kwargs):
        self.lyrics_calls.append((query, kwargs))
        if isinstance(self.lyrics_result, Exception):
            raise self.lyrics_result
        return self.lyrics_result

    async def resolve_song(self, player, song):
        if self.resolve_error is not None:
            raise self.resolve_error
        return self.resolve_result if self.resolve_result is not None else song

    async def fetch_playlist(self, reference, **kwargs):
        if self.fetch_playlist_error is not None:
            raise self.fetch_playlist_error
        return self.players[0], self.remote_playlist

    async def start_login(self, platform, on_qr, on_message):
        self.start_login_calls.append(platform)
        if self.start_login_error is not None:
            raise self.start_login_error
        await on_qr(b"png-bytes")
        await on_message("登录成功")


def make_song(plugin_import, **overrides):
    data = {
        "id": "s1",
        "source": "netease",
        "name": "歌名",
        "artists": "歌手",
        "duration": 61_000,
        "cover_url": "https://example.com/c.jpg",
        "audio_url": "https://example.com/a.mp3",
    }
    data.update(overrides)
    return plugin_import("core.model").Song(**data)


def make_result(player, songs, best=None, attempted=None):
    return SimpleNamespace(
        player=player,
        songs=songs,
        best_song=best if best is not None else (songs[0] if songs else None),
        attempted_sources=attempted or ["网易云音乐"],
    )


def build_api(plugin_import, make_config, tmp_path, raw=None):
    store_module = plugin_import("core.music_store")
    web_module = plugin_import("kira.web_api")
    store = store_module.MusicStore(tmp_path / "music.db")
    service = FakeService(store)
    api = web_module.MusicWebApi(make_config(raw or {}), service)
    return api, service, store


def body(response):
    return json.loads(response.body)


def run_api(plugin_import, make_config, tmp_path, scenario, raw=None):
    api, service, store = build_api(plugin_import, make_config, tmp_path, raw=raw)

    async def runner():
        await store.initialize()
        return await scenario(api, service, store)

    return asyncio.run(runner())


def test_list_sources_and_logins(plugin_import, make_config, tmp_path):
    raw = {
        "qqmusic": {"uin": "123", "cookies": "qqmusic_key=abc"},
        "kugou": {"cookies": "token=t; userid=u"},
    }
    api, service, _ = build_api(plugin_import, make_config, tmp_path, raw=raw)

    async def scenario():
        return await api.list_sources(), await api.list_logins()

    sources, logins = asyncio.run(scenario())
    assert sources["sources"][0] == {
        "name": "netease",
        "display_name": "网易云音乐",
        "supports_playlist_import": True,
    }
    by_name = {item["name"]: item for item in logins["platforms"]}
    assert by_name["qqmusic"]["configured"] is True
    assert by_name["kugou"]["configured"] is True
    assert by_name["qqmusic"]["status"] == "idle"
    assert by_name["qqmusic"]["qr_code"] is None


def test_start_login_states_and_errors(plugin_import, make_config, tmp_path):
    api, service, _ = build_api(plugin_import, make_config, tmp_path)

    async def scenario():
        unsupported = await api.start_login("bad")
        success = await api.start_login("qqmusic")
        logins = await api.list_logins()
        service.start_login_error = ValueError("login unavailable")
        value_error = await api.start_login("kugou")
        service.start_login_error = RuntimeError("network down")
        runtime_error = await api.start_login("qqmusic")
        return unsupported, success, logins, value_error, runtime_error

    unsupported, success, logins, value_error, runtime_error = asyncio.run(scenario())
    assert unsupported.status_code == 400
    assert body(unsupported)["message"] == "unsupported music login provider"
    assert success == {"status": "success"}
    qqmusic = next(item for item in logins["platforms"] if item["name"] == "qqmusic")
    assert qqmusic["status"] == "success"
    assert qqmusic["qr_code"] is None
    assert value_error.status_code == 400
    assert body(value_error)["message"] == "login unavailable"
    assert runtime_error.status_code == 502
    assert body(runtime_error)["message"] == "failed to start music login"


def test_search_validation_and_result(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        player = service.players[0]
        song = make_song(plugin_import)
        service.search_result = make_result(player, [song])
        missing = await api.search(FakeRequest({"query": ""}))
        bad_platform = await api.search(FakeRequest({"query": "歌名", "platform": 1}))
        result = await api.search(FakeRequest({"query": " 歌名 ", "platform": "netease"}))
        service.search_result = ValueError("Music source is unavailable: x")
        unavailable = await api.search(FakeRequest({"query": "歌名", "platform": "x"}))
        invalid_json = await api.search(FakeRequest(invalid_json=True))
        return missing, bad_platform, result, unavailable, invalid_json

    missing, bad_platform, result, unavailable, invalid_json = run_api(
        plugin_import, make_config, tmp_path, scenario
    )
    assert missing.status_code == 400
    assert body(missing)["message"] == "query must contain 1 to 200 characters"
    assert bad_platform.status_code == 400
    assert body(bad_platform)["message"] == "platform must be a string"
    assert result["source"] == "网易云音乐"
    assert result["attempted_sources"] == ["网易云音乐"]
    assert result["songs"][0]["id"] == "s1"
    assert result["songs"][0]["player"] == "netease"
    assert result["songs"][0]["is_favorite"] is False
    assert unavailable.status_code == 400
    assert "Music source is unavailable" in body(unavailable)["message"]
    assert invalid_json.status_code == 400
    assert body(invalid_json)["message"] == "query must contain 1 to 200 characters"


def test_lyrics_result_and_validation(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        player = service.players[0]
        song = make_song(plugin_import, lyrics="第一行\n第二行")
        service.lyrics_result = make_result(player, [song])
        result = await api.lyrics(FakeRequest({"query": "歌名", "artist": "歌手"}))
        service.lyrics_result = make_result(player, [])
        missing = await api.lyrics(FakeRequest({"query": "歌名"}))
        bad = await api.lyrics(FakeRequest({"query": "歌名", "artist": 1}))
        empty = await api.lyrics(FakeRequest({"query": ""}))
        return result, missing, bad, empty

    result, missing, bad, empty = run_api(
        plugin_import, make_config, tmp_path, scenario
    )
    assert result["lyrics"] == "第一行\n第二行"
    assert result["source"] == "网易云音乐"
    assert missing["lyrics"] is None
    assert missing["attempted_sources"] == ["网易云音乐"]
    assert bad.status_code == 400
    assert body(bad)["message"] == "artist and platform must be strings"
    assert empty.status_code == 400
    assert body(empty)["message"] == "query must contain 1 to 200 characters"


def test_favorites_history_and_song_validation(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        player = service.players[0]
        song = make_song(plugin_import)
        payload = {"song": {"player": "netease", **asdict(song)}, "favorite": True}
        favorite = await api.set_favorite(FakeRequest(payload))
        favorites = await api.list_favorites(FakeRequest(query={"limit": "10"}))
        duplicate = await api.set_favorite(FakeRequest(payload))
        not_favorite = await api.set_favorite(FakeRequest({**payload, "favorite": False}))
        after_remove = await api.list_favorites(FakeRequest())
        bad_favorite = await api.set_favorite(FakeRequest({"favorite": "yes"}))
        missing_id = await api.set_favorite(FakeRequest({"favorite": True, "song": {"name": "x"}}))
        negative_duration = await api.set_favorite(
            FakeRequest({"favorite": True, "song": {"id": "x", "player": "netease", "duration": -1}})
        )
        long_name = await api.set_favorite(
            FakeRequest({"favorite": True, "song": {"id": "x", "player": "netease", "name": "a" * 4097}})
        )
        bad_payload = await api.set_favorite(FakeRequest([]))
        stored_missing = await api.set_favorite(FakeRequest({"favorite": True, "stored_song_id": 999}))
        return (
            favorite,
            favorites,
            duplicate,
            not_favorite,
            after_remove,
            bad_favorite,
            missing_id,
            negative_duration,
            long_name,
            bad_payload,
            stored_missing,
        )

    results = run_api(plugin_import, make_config, tmp_path, scenario)
    favorite, favorites, duplicate, not_favorite, after_remove = results[:5]
    assert favorite["is_favorite"] is True
    assert isinstance(favorite["song_id"], int)
    assert favorites["total"] == 1
    assert favorites["items"][0]["song"]["is_favorite"] is True
    assert duplicate["song_id"] == favorite["song_id"]
    assert not_favorite["is_favorite"] is False
    assert after_remove["total"] == 0
    bad_favorite, missing_id, negative_duration, long_name, bad_payload, stored_missing = results[5:]
    assert bad_favorite.status_code == 400
    assert body(bad_favorite)["message"] == "favorite must be a boolean"
    assert missing_id.status_code == 400
    assert body(missing_id)["message"] == "song id must be a string or integer"
    assert negative_duration.status_code == 400
    assert body(negative_duration)["message"] == "duration must be a nonnegative integer"
    assert long_name.status_code == 400
    assert body(long_name)["message"] == "name must be a string of at most 4096 characters"
    assert bad_payload.status_code == 400
    assert body(bad_payload)["message"] == "favorite must be a boolean"
    assert stored_missing.status_code == 404
    assert body(stored_missing)["message"] == "stored song does not exist"


def test_history_flow(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        song = make_song(plugin_import)
        payload = {"song": {"player": "netease", **asdict(song)}}
        recorded = await api.record_play(FakeRequest(payload))
        history = await api.list_history(FakeRequest(query={"limit": "10"}))
        random = await api.random_history(FakeRequest())
        deleted = await api.delete_history(str(recorded["song_id"]))
        after_delete = await api.list_history(FakeRequest())
        missing = await api.delete_history("999999")
        cleared = await api.clear_history()
        return recorded, history, random, deleted, after_delete, missing, cleared

    recorded, history, random, deleted, after_delete, missing, cleared = run_api(
        plugin_import, make_config, tmp_path, scenario
    )
    assert isinstance(recorded["song_id"], int)
    assert history["total"] == 1
    assert history["items"][0]["song"]["name"] == "歌名"
    assert random["item"]["song"]["name"] == "歌名"
    assert deleted == {"deleted": True}
    assert after_delete["total"] == 0
    assert missing.status_code == 404
    assert body(missing)["message"] == "history entry does not exist"
    assert cleared == {"deleted": 0}


def test_play_flow_and_errors(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        player = service.players[0]
        song = make_song(plugin_import)
        saved = await api.set_favorite(
            FakeRequest({"song": {"player": "netease", **asdict(song)}, "favorite": False})
        )
        local_id = saved["song_id"]
        service.resolve_result = make_song(plugin_import)
        resolved = await api.play(FakeRequest({"stored_song_id": local_id}))
        missing_song = await api.play(FakeRequest({"stored_song_id": 999}))
        service.resolve_error = RuntimeError("resolve failed")
        resolve_failed = await api.play(FakeRequest({"stored_song_id": local_id}))
        service.resolve_error = None
        service.resolve_result = make_song(plugin_import, audio_url=None)
        no_audio = await api.play(FakeRequest({"stored_song_id": local_id}))
        service.resolve_result = None
        unavailable = await api.play(FakeRequest({"song": {"id": "x", "player": "unknown"}}))
        return resolved, missing_song, resolve_failed, no_audio, unavailable

    resolved, missing_song, resolve_failed, no_audio, unavailable = run_api(
        plugin_import, make_config, tmp_path, scenario
    )
    assert resolved["audio_url"] == "https://example.com/a.mp3"
    assert resolved["source"] == "网易云音乐"
    assert resolved["song"]["id"] == "s1"
    assert missing_song.status_code == 404
    assert body(missing_song)["message"] == "stored song does not exist"
    assert resolve_failed.status_code == 502
    assert body(resolve_failed)["message"] == "failed to resolve audio"
    assert no_audio.status_code == 502
    assert body(no_audio)["message"] == "audio is unavailable for this song"
    assert unavailable.status_code == 404
    assert body(unavailable)["message"] == "music source is unavailable"


def test_playlist_flow(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        created = await api.create_playlist(FakeRequest({"name": "我的歌单"}))
        playlist = body(created)
        playlist_id = str(playlist["id"])
        renamed = await api.rename_playlist(playlist_id, FakeRequest({"name": "改名歌单"}))
        service.remote_playlist = plugin_import("core.model").Playlist(
            id="remote-1",
            source="netease",
            name="远程歌单",
            songs=[make_song(plugin_import), make_song(plugin_import, id="s2")],
        )
        imported = await api.import_playlist(
            FakeRequest({"reference": "https://example.com/playlist", "platform": "netease"})
        )
        imported_body = body(imported)
        imported_id = str(imported_body["playlist"]["id"])
        songs = await api.list_playlist_songs(imported_id, FakeRequest())
        song_ids = [str(item["song_id"]) for item in songs["items"]]
        added = await api.add_playlist_song(
            playlist_id,
            FakeRequest(
                {"song": {"player": "netease", **asdict(make_song(plugin_import, id="s3"))}}
            ),
        )
        added_again = await api.add_playlist_song(
            playlist_id,
            FakeRequest(
                {"song": {"player": "netease", **asdict(make_song(plugin_import, id="s3"))}}
            ),
        )
        reordered = await api.reorder_playlist_songs(
            imported_id, FakeRequest({"song_ids": list(reversed(song_ids))})
        )
        removed = await api.remove_playlist_song(imported_id, song_ids[0])
        deleted = await api.delete_playlist(imported_id)
        after_delete = await api.get_playlist(imported_id)
        return (
            created,
            playlist,
            renamed,
            imported,
            imported_body,
            songs,
            added,
            added_again,
            reordered,
            removed,
            deleted,
            after_delete,
        )

    (
        created,
        playlist,
        renamed,
        imported,
        imported_body,
        songs,
        added,
        added_again,
        reordered,
        removed,
        deleted,
        after_delete,
    ) = run_api(plugin_import, make_config, tmp_path, scenario)
    assert created.status_code == 201
    assert playlist["name"] == "我的歌单"
    assert renamed == {"updated": True}
    assert imported.status_code == 201
    assert imported_body["source"] == "netease"
    assert imported_body["imported"] == 2
    assert imported_body["duplicates"] == 0
    assert imported_body["playlist"]["song_count"] == 2
    assert songs["total"] == 2
    assert len(songs["items"]) == 2
    assert added == {"added": True}
    assert added_again == {"added": False}
    assert reordered == {"updated": True}
    assert removed == {"deleted": True}
    assert deleted == {"deleted": True}
    assert after_delete.status_code == 404
    assert body(after_delete)["message"] == "playlist does not exist"


def test_playlist_validation(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        empty_name = await api.create_playlist(FakeRequest({"name": " "}))
        bad_id = await api.get_playlist("abc")
        missing = await api.get_playlist("999")
        bad_reference = await api.import_playlist(FakeRequest({"reference": ""}))
        bad_platform = await api.import_playlist(
            FakeRequest({"reference": "x", "platform": 1})
        )
        bad_song_ids = await api.reorder_playlist_songs("1", FakeRequest({"song_ids": "x"}))
        missing_song = await api.remove_playlist_song("1", "999")
        bad_pagination = await api.list_playlists(FakeRequest(query={"limit": "0"}))
        service.fetch_playlist_error = RuntimeError("remote failed")
        remote_failed = await api.import_playlist(FakeRequest({"reference": "x"}))
        return (
            empty_name,
            bad_id,
            missing,
            bad_reference,
            bad_platform,
            bad_song_ids,
            missing_song,
            bad_pagination,
            remote_failed,
        )

    results = run_api(plugin_import, make_config, tmp_path, scenario)
    empty_name, bad_id, missing, bad_reference, bad_platform, bad_song_ids, missing_song, bad_pagination, remote_failed = results
    assert empty_name.status_code == 400
    assert body(empty_name)["message"] == "name must contain 1 to 200 characters"
    assert bad_id.status_code == 400
    assert body(bad_id)["message"] == "playlist_id must be a positive integer"
    assert missing.status_code == 404
    assert body(missing)["message"] == "playlist does not exist"
    assert bad_reference.status_code == 400
    assert body(bad_reference)["message"] == "reference must contain 1 to 2000 characters"
    assert bad_platform.status_code == 400
    assert body(bad_platform)["message"] == "platform must be a string of at most 100 characters"
    assert bad_song_ids.status_code == 400
    assert body(bad_song_ids)["message"] == "song_ids must be an array of local song IDs"
    assert missing_song.status_code == 404
    assert body(missing_song)["message"] == "playlist song does not exist"
    assert bad_pagination.status_code == 400
    assert body(bad_pagination)["message"] == "limit must be between 1 and 200; offset must be nonnegative"
    assert remote_failed.status_code == 502
    assert body(remote_failed)["message"] == "remote failed"


def test_pagination_validation(plugin_import, make_config, tmp_path):
    async def scenario(api, service, store):
        not_int = await api.list_favorites(FakeRequest(query={"limit": "abc"}))
        too_large = await api.list_history(FakeRequest(query={"limit": "201"}))
        negative = await api.list_history(FakeRequest(query={"offset": "-1"}))
        return not_int, too_large, negative

    not_int, too_large, negative = run_api(
        plugin_import, make_config, tmp_path, scenario
    )
    assert not_int.status_code == 400
    assert body(not_int)["message"] == "limit and offset must be integers"
    assert too_large.status_code == 400
    assert body(too_large)["message"] == "limit must be between 1 and 200; offset must be nonnegative"
    assert negative.status_code == 400
    assert body(negative)["message"] == "limit must be between 1 and 200; offset must be nonnegative"
