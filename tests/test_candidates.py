from __future__ import annotations

import pytest


def test_store_and_resolve(plugin_import):
    candidates = plugin_import("core.candidates")
    song_cls = plugin_import("core.model").Song
    cache = candidates.CandidateCache(ttl_seconds=60, max_sessions=2)
    songs = [song_cls("1", name="a"), song_cls("2", name="b")]
    batch = cache.store("sid1", "netease", songs)
    assert len(batch.selection_id) == 12
    assert batch.player_name == "netease"
    assert batch.songs == songs
    assert cache.get("sid1") is batch
    assert len(cache) == 1

    got_batch, song = cache.resolve("sid1", 2, batch.selection_id)
    assert got_batch is batch
    assert song.id == "2"

    with pytest.raises(ValueError, match="候选编号必须是整数"):
        cache.resolve("sid1", True)
    with pytest.raises(ValueError, match="候选编号必须是整数"):
        cache.resolve("sid1", "1")
    with pytest.raises(ValueError, match="候选编号超出范围，当前有 2 首候选"):
        cache.resolve("sid1", 0)
    with pytest.raises(ValueError, match="候选编号超出范围，当前有 2 首候选"):
        cache.resolve("sid1", 3)
    with pytest.raises(ValueError, match="候选列表已更新"):
        cache.resolve("sid1", 1, "other-selection")
    with pytest.raises(ValueError, match="没有可用的候选歌曲"):
        cache.resolve("unknown", 1)


def test_empty_songs_rejected(plugin_import):
    candidates = plugin_import("core.candidates")
    cache = candidates.CandidateCache()
    with pytest.raises(ValueError, match="候选歌曲不能为空"):
        cache.store("sid", "netease", [])


def test_ttl_expiry(plugin_import, monkeypatch):
    candidates = plugin_import("core.candidates")
    song_cls = plugin_import("core.model").Song
    now = [100.0]
    monkeypatch.setattr(candidates.time, "monotonic", lambda: now[0])
    cache = candidates.CandidateCache(ttl_seconds=60, max_sessions=2)
    batch = cache.store("sid", "netease", [song_cls("1", name="a")])
    assert batch.expires_at == 160.0
    now[0] = 159.999
    assert cache.get("sid") is batch
    now[0] = 160.0
    assert cache.get("sid") is None
    assert len(cache) == 0
    assert len(cache) == 0


def test_lru_eviction_and_clear(plugin_import):
    candidates = plugin_import("core.candidates")
    song_cls = plugin_import("core.model").Song
    cache = candidates.CandidateCache(ttl_seconds=60, max_sessions=2)
    batch1 = cache.store("s1", "netease", [song_cls("1")])
    batch2 = cache.store("s2", "netease", [song_cls("2")])
    cache.store("s3", "netease", [song_cls("3")])
    assert cache.get("s1") is None
    assert cache.get("s2") is batch2
    assert len(cache) == 2

    cache.clear("s2")
    assert cache.get("s2") is None
    cache.clear_all()
    assert len(cache) == 0
    assert batch1.songs[0].id == "1"


def test_get_or_store_reuses_equivalent_batch(plugin_import, monkeypatch):
    candidates = plugin_import("core.candidates")
    song_cls = plugin_import("core.model").Song
    now = [100.0]
    monkeypatch.setattr(candidates.time, "monotonic", lambda: now[0])
    cache = candidates.CandidateCache(ttl_seconds=60, max_sessions=2)
    songs = [
        song_cls(
            "1",
            source="netease",
            name="a",
            artists="歌手",
            duration=1000,
            cover_url="https://example.com/c.jpg",
        )
    ]
    batch = cache.store("sid", "netease", songs)
    batch.image_sent = True

    now[0] = 120.0
    reused, is_reused = cache.get_or_store(
        "sid",
        "netease",
        [
            song_cls(
                "1",
                source="netease",
                name="a",
                artists="歌手",
                duration=1000,
                cover_url="https://example.com/c.jpg",
            )
        ],
    )

    assert is_reused is True
    assert reused is batch
    assert reused.selection_id == batch.selection_id
    assert reused.image_sent is True
    assert reused.expires_at == 180.0

    replacement, is_reused = cache.get_or_store(
        "sid", "netease", [song_cls("2", source="netease", name="b")]
    )
    assert is_reused is False
    assert replacement.selection_id != batch.selection_id
    assert replacement.image_sent is False
    assert cache.get("sid") is replacement


def test_get_or_store_replaces_different_source(plugin_import):
    candidates = plugin_import("core.candidates")
    song_cls = plugin_import("core.model").Song
    cache = candidates.CandidateCache(ttl_seconds=60)
    songs = [song_cls("1", source="netease", name="a")]
    batch = cache.store("sid", "netease", songs)

    replacement, is_reused = cache.get_or_store("sid", "kuwo", songs)

    assert is_reused is False
    assert replacement is not batch
    assert replacement.player_name == "kuwo"
    assert replacement.selection_id != batch.selection_id
