from __future__ import annotations

import asyncio
from types import SimpleNamespace


class FakePlayer:
    def __init__(
        self,
        name,
        display_name,
        priority,
        songs,
        *,
        preview_only=False,
        may_return_trial=False,
        trial_ids=(),
    ):
        self.platform = SimpleNamespace(name=name, display_name=display_name)
        self.platform_cfg = SimpleNamespace(priority=priority)
        self.preview_only = preview_only
        self.may_return_trial = may_return_trial
        self.songs = list(songs)
        self.trial_ids = set(trial_ids)
        self.fetch_calls = []
        self.extra_calls = []

    async def fetch_songs(self, keyword, limit, extra=None):
        self.fetch_calls.append((keyword, limit, extra))
        return list(self.songs)

    async def fetch_extra(self, song):
        self.extra_calls.append(song.id)
        if song.id in self.trial_ids:
            song.is_trial = True
            song.audio_url = f"https://example.com/{song.id}.mp3"
        return song


def make_song(plugin_import, song_id, *, is_trial=False):
    song_cls = plugin_import("core.model").Song
    return song_cls(
        song_id,
        source="test",
        name="歌名",
        artists="歌手",
        duration=200000,
        cover_url="https://example.com/cover.jpg",
        is_trial=is_trial,
    )


def build_service(plugin_import, make_config, players):
    service = plugin_import("core.music_service").MusicService(make_config({}))
    service.players = players
    return service


def test_search_skips_trial_source_and_uses_next(plugin_import, make_config):
    trial_song = make_song(plugin_import, "1")
    full_song = make_song(plugin_import, "2")
    trial_player = FakePlayer(
        "netease_api",
        "网易云API版",
        1,
        [trial_song],
        may_return_trial=True,
        trial_ids={"1"},
    )
    full_player = FakePlayer("kuwo", "酷我音乐", 2, [full_song])
    service = build_service(
        plugin_import, make_config, [trial_player, full_player]
    )

    async def scenario():
        return await service.search_songs("歌名")

    result = asyncio.run(scenario())
    assert result.player is full_player
    assert result.best_song is full_song
    assert result.songs == [full_song]
    assert result.attempted_sources == ["网易云API版", "酷我音乐"]
    assert result.skipped_trial_sources == []
    assert trial_player.extra_calls == ["1"]
    assert full_player.extra_calls == []


def test_search_uses_preview_only_source_only_when_explicit(plugin_import, make_config):
    apple_song = make_song(plugin_import, "apple-1", is_trial=True)
    apple_player = FakePlayer(
        "apple", "Apple Music", 1, [apple_song], preview_only=True
    )
    kuwo_song = make_song(plugin_import, "kuwo-1")
    kuwo_player = FakePlayer("kuwo", "酷我音乐", 2, [kuwo_song])
    service = build_service(plugin_import, make_config, [apple_player, kuwo_player])

    async def automatic():
        return await service.search_songs("歌名")

    auto = asyncio.run(automatic())
    assert auto.player is kuwo_player
    assert auto.skipped_trial_sources == ["Apple Music"]
    assert apple_player.fetch_calls == []

    async def explicit():
        return await service.search_songs("歌名", platform="apple")

    explicit_result = asyncio.run(explicit())
    assert explicit_result.player is apple_player
    assert explicit_result.best_song is apple_song
    assert explicit_result.songs == [apple_song]
    assert explicit_result.skipped_trial_sources == []
    assert len(apple_player.fetch_calls) == 1
    assert len(kuwo_player.fetch_calls) == 1


def test_search_falls_back_to_first_trial_when_all_sources_trial(
    plugin_import, make_config
):
    first_song = make_song(plugin_import, "1")
    second_song = make_song(plugin_import, "2")
    first_player = FakePlayer(
        "netease_api",
        "网易云API版",
        1,
        [first_song],
        may_return_trial=True,
        trial_ids={"1"},
    )
    second_player = FakePlayer(
        "qqmusic",
        "QQ音乐",
        2,
        [second_song],
        may_return_trial=True,
        trial_ids={"2"},
    )
    service = build_service(
        plugin_import, make_config, [first_player, second_player]
    )

    async def scenario():
        return await service.search_songs("歌名")

    result = asyncio.run(scenario())
    assert result.player is first_player
    assert result.best_song is first_song
    assert result.best_song.is_trial is True
    assert result.songs == [first_song]
    assert result.attempted_sources == ["网易云API版", "QQ音乐"]
    assert first_player.extra_calls == ["1"]
    assert second_player.extra_calls == ["2"]


def test_search_falls_back_to_trial_when_later_source_is_empty(
    plugin_import, make_config
):
    trial_song = make_song(plugin_import, "1")
    trial_player = FakePlayer(
        "netease_api",
        "网易云API版",
        1,
        [trial_song],
        may_return_trial=True,
        trial_ids={"1"},
    )
    empty_player = FakePlayer("kuwo", "酷我音乐", 2, [])
    service = build_service(plugin_import, make_config, [trial_player, empty_player])

    async def scenario():
        return await service.search_songs("歌名")

    result = asyncio.run(scenario())
    assert result.player is trial_player
    assert result.best_song.is_trial is True
    assert result.songs == [trial_song]
    assert len(empty_player.fetch_calls) == 1


def test_explicit_trial_source_is_not_auto_switched(plugin_import, make_config):
    trial_song = make_song(plugin_import, "1")
    trial_player = FakePlayer(
        "netease_api",
        "网易云API版",
        1,
        [trial_song],
        may_return_trial=True,
        trial_ids={"1"},
    )
    full_player = FakePlayer(
        "kuwo", "酷我音乐", 2, [make_song(plugin_import, "2")]
    )
    service = build_service(plugin_import, make_config, [trial_player, full_player])

    async def scenario():
        return await service.search_songs("歌名", platform="netease_api")

    result = asyncio.run(scenario())
    assert result.player is trial_player
    assert result.best_song.is_trial is False
    assert trial_player.extra_calls == []
    assert full_player.fetch_calls == []


def test_enrich_candidates_marks_trials(plugin_import, make_config):
    first_song = make_song(plugin_import, "1")
    second_song = make_song(plugin_import, "2")
    player = FakePlayer(
        "netease_api",
        "网易云API版",
        1,
        [first_song, second_song],
        may_return_trial=True,
        trial_ids={"1"},
    )
    service = build_service(plugin_import, make_config, [player])

    async def scenario():
        return await service.enrich_candidates(player, [first_song, second_song])

    songs = asyncio.run(scenario())
    assert songs == [first_song, second_song]
    assert first_song.is_trial is True
    assert second_song.is_trial is False
    assert set(player.extra_calls) == {"1", "2"}


def test_enrich_candidates_skips_sources_that_never_return_trials(
    plugin_import, make_config
):
    song = make_song(plugin_import, "1")
    player = FakePlayer("kuwo", "酷我音乐", 1, [song])
    service = build_service(plugin_import, make_config, [player])

    async def scenario():
        return await service.enrich_candidates(player, [song])

    songs = asyncio.run(scenario())
    assert songs == [song]
    assert player.extra_calls == []
