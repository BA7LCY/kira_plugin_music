from __future__ import annotations

import asyncio


def make_song(plugin_import, duration=277000):
    song_cls = plugin_import("core.model").Song
    return song_cls("123", source="netease_api", name="歌名", duration=duration)


def test_netease_api_detects_short_audio(plugin_import, make_config):
    module = plugin_import("core.platform.netease_api")
    player = module.NetEaseMusicAPI(make_config({}))
    song = make_song(plugin_import)

    async def fake_request(url, *, method="GET", data=None, headers=None):
        assert "id=123" in url
        return {
            "data": [
                {
                    "id": 123,
                    "url": "https://example.com/30s.mp3",
                    "time": 30000,
                    "br": 128000,
                }
            ]
        }

    player._request = fake_request
    result = asyncio.run(player.fetch_extra(song))
    assert result.is_trial is True
    assert result.audio_url == "https://example.com/30s.mp3"
    assert "试听" in result.note


def test_netease_api_detects_free_trial_info(plugin_import, make_config):
    module = plugin_import("core.platform.netease_api")
    player = module.NetEaseMusicAPI(make_config({}))
    song = make_song(plugin_import)

    async def fake_request(url, *, method="GET", data=None, headers=None):
        return {
            "data": [
                {
                    "id": 123,
                    "url": "https://example.com/preview.mp3",
                    "freeTrialInfo": {"start": 0, "end": 30},
                }
            ]
        }

    player._request = fake_request
    result = asyncio.run(player.fetch_extra(song))
    assert result.is_trial is True
    assert "试听" in result.note


def test_netease_api_full_song_is_not_trial(plugin_import, make_config):
    module = plugin_import("core.platform.netease_api")
    player = module.NetEaseMusicAPI(make_config({}))
    song = make_song(plugin_import)

    async def fake_request(url, *, method="GET", data=None, headers=None):
        return {
            "data": [
                {
                    "id": 123,
                    "url": "https://example.com/full.mp3",
                    "time": 277000,
                    "br": 320000,
                }
            ]
        }

    player._request = fake_request
    result = asyncio.run(player.fetch_extra(song))
    assert result.is_trial is False
    assert result.note is None
    assert result.audio_url == "https://example.com/full.mp3"


def test_apple_preview_only_search_marks_trial(plugin_import, make_config):
    module = plugin_import("core.platform.apple")
    player = module.AppleMusic(make_config({}))

    async def fake_request(url):
        return {
            "results": [
                {
                    "trackId": 1,
                    "trackName": "歌名",
                    "artistName": "歌手",
                    "trackTimeMillis": 200000,
                    "previewUrl": "https://example.com/preview.m4a",
                    "artworkUrl100": "https://example.com/100x100bb.jpg",
                    "trackViewUrl": "https://example.com/song",
                    "collectionName": "专辑",
                }
            ]
        }

    player._request = fake_request
    songs = asyncio.run(player.fetch_songs("歌名", 5))
    assert player.preview_only is True
    assert len(songs) == 1
    assert songs[0].is_trial is True
    assert songs[0].audio_url == "https://example.com/preview.m4a"
    assert songs[0].note == "专辑"


def test_trial_source_flags_are_exposed(plugin_import):
    assert plugin_import("core.platform.apple").AppleMusic.preview_only is True
    assert plugin_import("core.platform.soda").SodaMusic.preview_only is True
    assert plugin_import("core.platform.qqmusic.qqmusic").QQMusic.may_return_trial is True
    assert (
        plugin_import("core.platform.netease_api").NetEaseMusicAPI.may_return_trial
        is True
    )
